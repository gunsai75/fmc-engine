"""Lab 3 starter. Fill in each function, then run `fmc check`."""
import pandas as pd

DATA_PATH = "data/iris.csv"  # keep paths relative to the lab folder


def load_data() -> pd.DataFrame:
    raise NotImplementedError("Checkpoint 1: load data/iris.csv")


def clean(df: pd.DataFrame) -> pd.DataFrame:
    raise NotImplementedError("Checkpoint 2: remove missing values")


def species_summary(df: pd.DataFrame) -> pd.DataFrame:
    raise NotImplementedError("Checkpoint 3: per-species means")


def train_and_evaluate(df: pd.DataFrame) -> float:
    raise NotImplementedError("Checkpoint 4: train a classifier, return accuracy")
