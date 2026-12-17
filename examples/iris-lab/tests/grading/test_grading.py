"""Hidden grading tests. Run by `fmc grade` inside the lab image for every submission."""
import math


def _df():
    import solution
    return solution.load_data()


def test_load_shape():
    df = _df()
    assert df.shape == (150, 5)


def test_clean():
    import solution
    df = solution.clean(_df())
    assert df.isna().sum().sum() == 0
    assert len(df) == 147


def test_summary_values():
    import solution
    s = solution.species_summary(solution.clean(_df()))
    assert math.isclose(s.loc["setosa", "petal_length"], 1.4612, abs_tol=0.01)
    assert math.isclose(s.loc["virginica", "sepal_length"], 6.5816, abs_tol=0.01)


def test_model_accuracy():
    import solution
    assert solution.train_and_evaluate(solution.clean(_df())) >= 0.9
