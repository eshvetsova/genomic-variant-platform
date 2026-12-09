import logging

from app.core import logging_config


def test_logging_configuration_initial_and_repeat_calls(monkeypatch):
    root = logging.getLogger()
    previous_handlers = root.handlers[:]
    previous_level = root.level
    monkeypatch.setattr(logging_config, "_configured", False)
    try:
        logging_config.configure_logging("WARNING")
        assert root.level == logging.WARNING
        assert root.handlers
        logging_config.configure_logging("ERROR")
        assert root.level == logging.ERROR
    finally:
        root.handlers = previous_handlers
        root.setLevel(previous_level)
