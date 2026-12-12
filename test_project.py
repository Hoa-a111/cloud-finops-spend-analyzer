import pytest
from project import analyze_spend, init_sample_db, recommend_commitments


def test_init_sample_db(tmp_path):
    db_file = tmp_path / "sample.db"
    count_first = init_sample_db(str(db_file))
    count_second = init_sample_db(str(db_file))
    assert db_file.exists()
    assert count_first == 22
    assert count_second == 22


def test_analyze_spend(tmp_path):
    db_file = tmp_path / "sample.db"
    init_sample_db(str(db_file))
    findings = analyze_spend(str(db_file), anomaly_multiplier=1.5)
    assert len(findings["anomalies"]) == 1
    assert findings["anomalies"][0]["usage_date"] == "2026-12-07"
    assert findings["anomalies"][0]["daily_spend"] == 280.0
    untagged_ids = {row["resource_id"] for row in findings["untagged_resources"]}
    assert untagged_ids == {"ec2-orphan-01", "s3-spike-job"}
    with pytest.raises(ValueError):
        analyze_spend(str(db_file), anomaly_multiplier=1.0)


def test_recommend_commitments(tmp_path):
    db_file = tmp_path / "sample.db"
    out_csv = tmp_path / "commitments.csv"
    init_sample_db(str(db_file))
    recs = recommend_commitments(
        str(db_file),
        min_utilization_days=5,
        discount_rate=0.30,
        output_csv=str(out_csv),
    )
    assert out_csv.exists()
    assert len(recs) == 3
    assert recs[0]["resource_id"] == "ec2-prod-api"
    assert recs[0]["estimated_30d_savings"] == 360.0
    with pytest.raises(ValueError):
        recommend_commitments(str(db_file), discount_rate=1.5, output_csv=str(out_csv))
