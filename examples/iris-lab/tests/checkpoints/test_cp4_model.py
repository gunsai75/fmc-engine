def test_model():
    import solution
    acc = solution.train_and_evaluate(solution.clean(solution.load_data()))
    assert acc >= 0.9, f"accuracy {acc:.2f} is below 0.90"
