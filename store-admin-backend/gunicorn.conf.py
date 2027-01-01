"""Read by gunicorn on its own (it looks for this file where it is started).
Workers, threads and timeouts stay on the command line in the Dockerfile."""


def post_worker_init(worker):
    # Here rather than in an AppConfig: only the web server should restore the
    # demo, never `manage.py` commands or the test suite.
    from organizations.demo_session import start_demo_restorer

    start_demo_restorer()
