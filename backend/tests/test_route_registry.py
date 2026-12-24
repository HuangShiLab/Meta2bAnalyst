"""Every operation is served by exactly one handler, and /docs lists exactly those.

``POST /sessions/{id}/analyze/metabolomics`` was registered twice. Starlette
always answered with the first registration -- the Multi-omics page's handler,
whose request has ``data_source`` -- while FastAPI's OpenAPI generator keys
operations by ``path[method]`` and so described the second, dead one
(``analysis_type='all'``, no ``data_source``). /docs advertised a request body
the server never read.
"""
from collections import Counter

from starlette.routing import Mount

from app.main import app

METABOLOMICS = "/api/v1/sessions/{session_id}/analyze/metabolomics"
HTTP_METHODS = ("get", "post", "put", "delete", "patch")


def _operations(routes, prefix=""):
    """(method, full path) of every request handler, included routers followed."""
    out = []
    for route in routes:
        if isinstance(route, Mount):
            continue
        included = getattr(route, "original_router", None)  # FastAPI >= 0.130 keeps routers whole
        if included is not None:
            out += _operations(included.routes, prefix + (route.include_context.prefix or ""))
            continue
        nested = getattr(route, "routes", None)
        if nested is not None and not getattr(route, "methods", None):
            out += _operations(nested, prefix + getattr(route, "path", ""))
            continue
        for method in getattr(route, "methods", None) or ():
            if method not in ("HEAD", "OPTIONS"):
                out.append((method, prefix + getattr(route, "path", "")))
    return out


def _documented_operations():
    spec = app.openapi()
    return {(method.upper(), path)
            for path, item in spec["paths"].items()
            for method in item if method in HTTP_METHODS}


def test_no_operation_is_registered_twice():
    operations = _operations(app.routes)
    assert len(operations) > 100
    assert [op for op, n in Counter(operations).items() if n > 1] == []


#: the framework's own pages: served, but never part of the document
BUILT_IN = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


def test_docs_list_exactly_the_registered_api_operations():
    registered = {(m, p) for m, p in _operations(app.routes) if p not in BUILT_IN}
    assert sum(1 for _m, p in registered if p.startswith("/api/v1")) > 100
    assert registered == _documented_operations()


def test_docs_describe_the_handler_that_serves_the_metabolomics_endpoint():
    spec = app.openapi()
    operation = spec["paths"][METABOLOMICS]["post"]
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    model = schema["$ref"].rsplit("/", 1)[-1]
    properties = spec["components"]["schemas"][model]["properties"]
    # the serving handler (MetabolomicsRequest), not the dead 'all' variant
    assert properties["analysis_type"]["default"] == "pca"
    assert "data_source" in properties
