"""Real adapters for the external services. Each reads its key from an environment variable.

None of them runs in the demo or the tests, which use the fixture versions. All HTTP goes
through :func:`_http.send`, so tests can inject a fake opener and check the request shape
with no network.
"""
