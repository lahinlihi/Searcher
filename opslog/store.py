"""운영 기록 DB — data/ops.db.

공고 DB(data/tenders.db)와 파일을 나눈다. 로그 쓰기가 크롤의 대량 쓰기와 잠금을 다투지 않게.
표는 쓰는 모듈이 각자 만든다(errors, jobs, audit, alerts).
"""
import os
import sqlite3

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'ops.db')


def connect():
    os.makedirs(os.path.dirname(DB_PATH) or '.', exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    return conn


def has_table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None
