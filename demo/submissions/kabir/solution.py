"""Lab 3 reference solution."""
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split

DATA_PATH = "C:\\Users\\Kabir\\Downloads\\iris.csv"
FEATURES = ["sepal_length", "sepal_width", "petal_length", "petal_width"]


def load_data() -> pd.DataFrame:
    return pd.read_csv(DATA_PATH)


def clean(df: pd.DataFrame) -> pd.DataFrame:
    return df.dropna().reset_index(drop=True)


def species_summary(df: pd.DataFrame) -> pd.DataFrame:
    return df.groupby("species")[FEATURES].mean()


def train_and_evaluate(df: pd.DataFrame) -> float:
    X_train, X_test, y_train, y_test = train_test_split(
        df[FEATURES], df["species"], test_size=0.3, random_state=42, stratify=df["species"])
    model = LogisticRegression(max_iter=500).fit(X_train, y_train)
    return float(model.score(X_test, y_test))
