import argparse
from contextlib import closing
import csv
import sqlite3
import statistics
from tabulate import tabulate


def init_sample_db(db_path):
    sample_rows = []
    normal_days = [
        "2026-12-01",
        "2026-12-02",
        "2026-12-03",
        "2026-12-04",
        "2026-12-05",
        "2026-12-06",
    ]
    for day in normal_days:
        sample_rows.extend(
            [
                (day, "ec2-prod-api", "EC2", 40.00, "platform", "CC-100"),
                (day, "rds-main", "RDS", 30.00, "data", "CC-200"),
                (day, "ec2-orphan-01", "EC2", 25.00, "", "CC-300"),
            ]
        )
    sample_rows.extend(
        [
            ("2026-12-07", "ec2-prod-api", "EC2", 40.00, "platform", "CC-100"),
            ("2026-12-07", "rds-main", "RDS", 30.00, "data", "CC-200"),
            ("2026-12-07", "ec2-orphan-01", "EC2", 25.00, "", "CC-300"),
            ("2026-12-07", "s3-spike-job", "S3", 185.00, "ml-team", ""),
        ]
    )

    with closing(sqlite3.connect(str(db_path))) as conn:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cloud_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    usage_date TEXT NOT NULL,
                    resource_id TEXT NOT NULL,
                    service TEXT NOT NULL,
                    daily_cost REAL NOT NULL,
                    owner TEXT,
                    cost_center TEXT
                )
                """
            )
            current_count = conn.execute("SELECT COUNT(*) FROM cloud_usage").fetchone()[0]
            if current_count == 0:
                conn.executemany(
                    """
                    INSERT INTO cloud_usage (
                        usage_date, resource_id, service, daily_cost, owner, cost_center
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    sample_rows,
                )
        return conn.execute("SELECT COUNT(*) FROM cloud_usage").fetchone()[0]


def analyze_spend(db_path, anomaly_multiplier=1.5):
    if anomaly_multiplier <= 1:
        raise ValueError("anomaly_multiplier must be greater than 1")

    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.row_factory = sqlite3.Row
        daily_rows = conn.execute(
            """
            SELECT usage_date, SUM(daily_cost) AS daily_spend
            FROM cloud_usage
            GROUP BY usage_date
            ORDER BY usage_date
            """
        ).fetchall()
        untagged_rows = conn.execute(
            """
            SELECT
                resource_id,
                service,
                COALESCE(NULLIF(TRIM(owner), ''), '<MISSING>') AS owner,
                COALESCE(NULLIF(TRIM(cost_center), ''), '<MISSING>') AS cost_center,
                ROUND(SUM(daily_cost), 2) AS total_cost
            FROM cloud_usage
            WHERE owner IS NULL OR TRIM(owner) = ''
               OR cost_center IS NULL OR TRIM(cost_center) = ''
            GROUP BY resource_id, service, owner, cost_center
            ORDER BY total_cost DESC
            """
        ).fetchall()

    anomalies = []
    if daily_rows:
        baseline = statistics.median(row["daily_spend"] for row in daily_rows)
        threshold = baseline * anomaly_multiplier
        for row in daily_rows:
            if row["daily_spend"] > threshold:
                anomalies.append(
                    {
                        "usage_date": row["usage_date"],
                        "daily_spend": round(row["daily_spend"], 2),
                        "baseline_median": round(baseline, 2),
                        "excess": round(row["daily_spend"] - baseline, 2),
                    }
                )

    untagged_resources = [dict(row) for row in untagged_rows]
    return {"anomalies": anomalies, "untagged_resources": untagged_resources}


def recommend_commitments(
    db_path,
    min_utilization_days=5,
    discount_rate=0.30,
    output_csv="commitments.csv",
):
    if min_utilization_days < 1:
        raise ValueError("min_utilization_days must be at least 1")
    if not (0 < discount_rate < 1):
        raise ValueError("discount_rate must be between 0 and 1")

    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT
                resource_id,
                service,
                COUNT(DISTINCT usage_date) AS active_days,
                AVG(daily_cost) AS avg_daily_cost
            FROM cloud_usage
            GROUP BY resource_id, service
            HAVING COUNT(DISTINCT usage_date) >= ?
            ORDER BY avg_daily_cost DESC
            """,
            (min_utilization_days,),
        ).fetchall()

    recommendations = []
    for row in rows:
        projected_30d = round(row["avg_daily_cost"] * 30, 2)
        savings_30d = round(projected_30d * discount_rate, 2)
        recommendations.append(
            {
                "resource_id": row["resource_id"],
                "service": row["service"],
                "active_days": row["active_days"],
                "avg_daily_cost": round(row["avg_daily_cost"], 2),
                "projected_30d_cost": projected_30d,
                "estimated_30d_savings": savings_30d,
            }
        )

    fieldnames = [
        "resource_id",
        "service",
        "active_days",
        "avg_daily_cost",
        "projected_30d_cost",
        "estimated_30d_savings",
    ]
    with open(output_csv, "w", newline="", encoding="utf-8") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(recommendations)

    return recommendations


def main():
    parser = argparse.ArgumentParser(description="Cloud FinOps Spend & Commitment Analyzer")
    parser.add_argument("--db", default="finops.db", help="Path to SQLite usage database")
    parser.add_argument("--multiplier", type=float, default=1.5, help="Anomaly median multiplier")
    parser.add_argument("--min-days", type=int, default=5, help="Minimum active days")
    parser.add_argument("--discount", type=float, default=0.30, help="Commitment discount rate")
    parser.add_argument("--output", default="commitments.csv", help="Output CSV path")
    args = parser.parse_args()

    init_sample_db(args.db)
    findings = analyze_spend(args.db, anomaly_multiplier=args.multiplier)

    print("\n=== COST ANOMALIES ===")
    if findings["anomalies"]:
        print(tabulate(findings["anomalies"], headers="keys", tablefmt="github", floatfmt=".2f"))
    else:
        print("Không phát hiện ngày có chi phí vượt ngưỡng.")

    print("\n=== UNTAGGED SPEND (MISSING owner OR cost_center) ===")
    if findings["untagged_resources"]:
        print(
            tabulate(
                findings["untagged_resources"],
                headers="keys",
                tablefmt="github",
                floatfmt=".2f",
            )
        )
    else:
        print("Tất cả tài nguyên đều đầy đủ tag owner và cost_center.")

    recommend_commitments(
        args.db,
        min_utilization_days=args.min_days,
        discount_rate=args.discount,
        output_csv=args.output,
    )
    print(f"\nĐã xuất báo cáo tối ưu gói cam kết tại: {args.output}")


if __name__ == "__main__":
    main()
