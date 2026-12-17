def test_clean():
    import solution
    df = solution.clean(solution.load_data())
    assert df.isna().sum().sum() == 0, "there are still missing values"
    assert len(df) == 147, f"expected 147 rows after cleaning, got {len(df)}"
