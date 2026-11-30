"""Configuration for the loopback-only synthetic BI demo."""

import os

SECRET_KEY = os.environ['SUPERSET_SECRET_KEY']
SQLALCHEMY_DATABASE_URI = 'sqlite:////app/superset_home/bank_bi_metadata.sqlite3'
