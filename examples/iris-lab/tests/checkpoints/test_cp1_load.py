def test_load():
    import solution
    df = solution.load_data()
    assert df.shape == (150, 5), f"expected 150 rows x 5 columns, got {df.shape}"
    assert list(df.columns)[-1] == "species"
