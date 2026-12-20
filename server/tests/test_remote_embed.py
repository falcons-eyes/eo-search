"""Remote embedding/rerank mode (EMBED_URL): a stub service in a thread, no model loaded."""

import base64
import importlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest



def _pkg():
    for name in ("eo_search", "pai_ask"):
        try:
            return importlib.import_module(name).__name__
        except ImportError:
            continue
    raise ImportError("no package")


DIM = 8
KEY = "test-key"


class _Stub(BaseHTTPRequestHandler):
    calls: list = []
    fail = 0

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Stub.calls.append((self.path, body))
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            self.send_response(401); self.end_headers(); return
        if _Stub.fail:
            _Stub.fail -= 1
            self.send_response(503); self.end_headers(); return
        if self.path == "/v1/embeddings":
            data = []
            for i, t in enumerate(body["input"]):
                v = np.zeros(DIM, dtype="<f4"); v[len(t) % DIM] = 1.0
                data.append({"index": i, "embedding": base64.b64encode(v.tobytes()).decode()})
            out = {"data": list(reversed(data))}  # out of order on purpose
        else:
            out = {"results": [{"index": i, "relevance_score": float(len(d))} for i, d in enumerate(body["documents"])][::-1]}
        b = json.dumps(out).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


@pytest.fixture()
def stub(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _Stub.calls, _Stub.fail = [], 0
    monkeypatch.setenv("EMBED_URL", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setenv("EMBED_API_KEY", KEY)
    yield srv
    srv.shutdown()


def _mods():
    p = _pkg()
    return importlib.import_module(p + ".embed"), importlib.import_module(p + ".rerank")


def test_remote_embedder_loads_no_model_and_orders_vectors(stub, monkeypatch):
    embed, _ = _mods()
    monkeypatch.setattr(embed, "REMOTE_BATCH", 3)
    e = embed.Embedder("BAAI/bge-m3", max_len=512)
    assert e.model is None and e.dim == DIM
    texts = ["a", "bb", "ccc", "dddd", "eeeee"]
    v = e.encode(texts)
    assert v.shape == (5, DIM) and v.dtype == np.float32
    assert [int(np.argmax(r)) for r in v] == [len(t) % DIM for t in texts]
    sent = [b for p, b in _Stub.calls if p == "/v1/embeddings"][1:]  # first call is the dim probe
    assert [len(b["input"]) for b in sent] == [3, 2]
    assert all(b["model"] == "BAAI/bge-m3" and b["max_len"] == 512 and b["encoding_format"] == "base64" for b in sent)
    q = e.encode_query("xyz")
    assert int(np.argmax(q)) == 3


def test_remote_retries_once_on_5xx(stub):
    embed, _ = _mods()
    e = embed.Embedder("BAAI/bge-m3")
    _Stub.fail = 1
    assert e.encode(["ab"]).shape == (1, DIM)
    _Stub.fail = 2
    with pytest.raises(RuntimeError):
        e.encode(["ab"])


def test_service_down_at_start_uses_default_dim(monkeypatch):
    embed, _ = _mods()
    monkeypatch.setenv("EMBED_URL", "http://127.0.0.1:9")  # nothing listens
    monkeypatch.setenv("EMBED_API_KEY", KEY)
    monkeypatch.setenv("EMBED_DIM", "1024")
    e = embed.Embedder("BAAI/bge-m3")
    assert e.model is None and e.dim == 1024
    with pytest.raises(RuntimeError):
        e.encode_query("q")


def test_url_without_key_is_an_error(monkeypatch):
    embed, _ = _mods()
    monkeypatch.setenv("EMBED_URL", "http://127.0.0.1:9")
    monkeypatch.delenv("EMBED_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        embed.Embedder("BAAI/bge-m3")


def test_remote_reranker_scores_in_input_order(stub):
    _, rerank = _mods()
    r = rerank.Reranker("BAAI/bge-reranker-v2-m3", max_len=320)
    assert r.model is None
    docs = ["x", "yyy", "z" * 900]
    s = r.score("q", docs)
    assert s.tolist() == [1.0, 3.0, float(rerank.DOC_CHARS)]
    body = [b for p, b in _Stub.calls if p == "/v1/rerank"][0]
    assert body["max_len"] == 320 and len(body["documents"][2]) == rerank.DOC_CHARS
    assert r.score("q", []).shape == (0,)
