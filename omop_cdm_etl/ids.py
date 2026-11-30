"""원본 id(UUID 등) → CDM 정수 id. 대응표를 파일로 남겨 다시 돌려도 같은 번호가 나오게 한다."""
from pathlib import Path

import pandas as pd


class IdMap:
    def __init__(self, path):
        self.path = Path(path)
        self.ids = {}
        if self.path.exists():
            # keep_default_na=False: 원본 키 "NA", "null" 이 빈 값으로 읽혀 번호가 바뀌지 않게
            t = pd.read_csv(self.path, dtype={"source_value": str, "cdm_id": "int64"}, keep_default_na=False)
            self.ids = dict(zip(t.source_value, t.cdm_id))

    def assign(self, keys):
        """처음 보는 키에 (지금까지 최대값 + 1) 부터 번호를 준다. 입력에 처음 나온 순서대로.

        정렬하지 않고 등장 순서를 쓰는 이유: 청크 크기를 바꿔도 번호가 같다.
        """
        nxt = max(self.ids.values(), default=0) + 1
        for k in pd.unique(pd.Series(keys).dropna()):
            if k not in self.ids:
                self.ids[k] = nxt
                nxt += 1

    def get(self, keys):
        return pd.Series(keys).map(self.ids).astype("Int64")

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"source_value": list(self.ids), "cdm_id": list(self.ids.values())}).to_csv(
            self.path, index=False)
