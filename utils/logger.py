"""Logging configuration for unmei-chan."""

import logging
import sys


def setup_logger():
    """Create and configure the application logger with stdout output."""
    logger = logging.getLogger("unmei-chan")
    logger.setLevel(logging.INFO)

    # Format: [Waktu] [Level] [Modul] - Pesan
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(name)s - %(message)s')

    # Handler untuk stdout (biar bisa dibaca via docker logs)
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setFormatter(formatter)
    logger.addHandler(stdout_handler)

    return logger

logger = setup_logger()
