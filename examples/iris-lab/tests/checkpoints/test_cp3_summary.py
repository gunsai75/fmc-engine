def test_summary():
    import solution
    s = solution.species_summary(solution.clean(solution.load_data()))
    assert set(s.index) == {"setosa", "versicolor", "virginica"}
    assert "petal_length" in s.columns
