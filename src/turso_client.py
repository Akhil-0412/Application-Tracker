import base64

import requests

_SESSION = requests.Session()  # shared: keep-alive avoids a TLS handshake per statement

class Row(dict):
    """Dict row that also supports r[0], like sqlite3.Row, so the same code runs on both backends."""

    def __getitem__(self, k):
        return list(self.values())[k] if isinstance(k, int) else super().__getitem__(k)


class TursoCursor:
    def __init__(self, data):
        self.data = data
        self.lastrowid = data.get("last_insert_rowid")
        
    def fetchall(self):
        cols = [c["name"] for c in self.data.get("cols", [])]
        res = []
        for row in self.data.get("rows", []):
            parsed_row = []
            for col_obj in row:
                if col_obj["type"] == "null":
                    parsed_row.append(None)
                elif col_obj["type"] == "integer":
                    parsed_row.append(int(col_obj["value"]))
                elif col_obj["type"] == "blob":  # Hrana wire format is base64; the column holds real bytes
                    parsed_row.append(base64.b64decode(col_obj["base64"] + "=" * (-len(col_obj["base64"]) % 4)))  # server omits padding
                elif col_obj["type"] == "float":
                    parsed_row.append(float(col_obj["value"]))
                elif col_obj["type"] == "blob":  # Hrana sends blobs as unpadded base64
                    b64 = col_obj["base64"]
                    parsed_row.append(base64.b64decode(b64 + "=" * (-len(b64) % 4)))
                else:
                    parsed_row.append(col_obj["value"])
            res.append(Row(zip(cols, parsed_row)))
        return res

    def fetchone(self):
        rows = self.fetchall()
        return rows[0] if rows else None

class TursoConnection:
    def __init__(self, url: str, auth_token: str):
        if url.startswith("libsql://"):
            url = url.replace("libsql://", "https://")
        
        # Clean up any accidental copy-paste newlines or quotes from environment variables
        self.url = url.split('=')[-1].strip().strip('"').strip("'").rstrip("/") + "/v2/pipeline"
        self.token = auth_token.split('=')[-1].strip().strip('"').strip("'")

    @staticmethod
    def _args(params):
        args = []
        for p in params or ():
            if p is None:
                args.append({"type": "null"})
            elif isinstance(p, int):
                args.append({"type": "integer", "value": str(p)})
            elif isinstance(p, (bytes, bytearray)):
                args.append({"type": "blob", "base64": base64.b64encode(p).decode()})
            elif isinstance(p, float):
                args.append({"type": "float", "value": p})
            else:
                args.append({"type": "text", "value": str(p)})
        return args

    def execute_many(self, stmts):
        """Run [(sql, params), ...] in ONE pipeline request; returns a list of TursoCursor."""
        data = {"requests": [{"type": "execute", "stmt": {"sql": q, "args": self._args(p)}} for q, p in stmts]
                + [{"type": "close"}]}
        res = _SESSION.post(self.url, headers={"Authorization": f"Bearer {self.token}"}, json=data)
        if res.status_code != 200:
            raise Exception(f"Turso Error: {res.text}")
        out = []
        results = res.json()["results"][:len(stmts)]
        if len(results) != len(stmts):
            raise Exception("Turso Error: incomplete pipeline response")
        for r in results:
            if r.get("type") == "error":
                raise Exception(f"Turso Error: {r.get('error')}")
            out.append(TursoCursor(r["response"]["result"]))
        return out

    def execute(self, query: str, params=None):
        return self.execute_many([(query, params)])[0]

    def close(self):
        pass

    def commit(self):
        # HTTP API Auto-commits on execute for non-transaction queries
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass
