#!/usr/bin/env python3
"""构造检索评测的冻结快照库（fixture）

为什么需要 fixture：
  回归门禁的职责是「防代码退化」，不是「测时间流逝」。但 retrieval.py 的时间衰减
  会让老新闻分数单调下滑，同时线上 news.db 每天增长、新新闻挤掉 top-k ——
  固定标注集跑在漂移的库上，指标会随时间自然跌破 baseline，触发误报。
  （2026-12-14 的连续 4 轮门禁失败就是这个问题，详见工作日志。）

fixture 做了什么：
  从源库导出「带 embedding 的新闻」到一个独立的小库，配合 EVAL_REFERENCE_TIME
  锁定参考时间，让检索指标只随代码变、不随时间/数据量变。

用法：
  python evals/build_fixture.py                 # 默认读 data/news.db
  python evals/build_fixture.py --source path   # 指定源库

输出：evals/fixtures/news.db（覆盖写）
"""

import argparse
import os
import sqlite3
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SOURCE = os.path.join(BASE_DIR, "data", "news.db")
FIXTURE_DIR = os.path.join(BASE_DIR, "evals", "fixtures")
FIXTURE_DB = os.path.join(FIXTURE_DIR, "news.db")


def build(source_path: str, fixture_path: str) -> dict:
    """从源库导出带 embedding 的新闻到 fixture 库

    只导出 embedding IS NOT NULL 的行 —— retrieval._load_docs_sqlite 只读这些，
    没必要把没 embedding 的新闻也搬进来占体积。
    """
    if not os.path.exists(source_path):
        raise FileNotFoundError(f"源库不存在: {source_path}")

    os.makedirs(os.path.dirname(fixture_path), exist_ok=True)
    if os.path.exists(fixture_path):
        os.remove(fixture_path)

    src = sqlite3.connect(source_path)
    try:
        # 复制 news 表 schema（含 embedding 列等全部字段）
        schema_row = src.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='news'"
        ).fetchone()
        if schema_row is None:
            raise RuntimeError("源库没有 news 表")
        news_schema = schema_row[0]

        # 复制 news 表上的索引（如果有）
        index_rows = src.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type='index' AND tbl_name='news' AND sql IS NOT NULL"
        ).fetchall()

        # 读全部带 embedding 的行
        cursor = src.execute(
            "SELECT * FROM news WHERE embedding IS NOT NULL ORDER BY id"
        )
        col_names = [d[0] for d in cursor.description]
        rows = cursor.fetchall()
        if not rows:
            raise RuntimeError("源库没有带 embedding 的新闻，无法构造 fixture")
    finally:
        src.close()

    dst = sqlite3.connect(fixture_path)
    try:
        dst.execute(news_schema)
        for idx_row in index_rows:
            dst.execute(idx_row[0])
        placeholders = ",".join("?" * len(col_names))
        dst.executemany(
            f"INSERT INTO news ({','.join(col_names)}) VALUES ({placeholders})",
            rows,
        )
        dst.commit()
        count = dst.execute("SELECT count(*) FROM news").fetchone()[0]
    finally:
        dst.close()

    return {
        "source": source_path,
        "fixture": fixture_path,
        "rows": count,
        "size_bytes": os.path.getsize(fixture_path),
    }


def main():
    ap = argparse.ArgumentParser(description="构造检索评测 fixture 库")
    ap.add_argument("--source", default=DEFAULT_SOURCE, help="源库路径")
    ap.add_argument("--output", default=FIXTURE_DB, help="fixture 输出路径")
    args = ap.parse_args()

    info = build(args.source, args.output)
    print(f"[fixture] 源库: {info['source']}")
    print(f"[fixture] 输出: {info['fixture']}")
    print(f"[fixture] 新闻数: {info['rows']}")
    print(f"[fixture] 体积: {info['size_bytes']} 字节 ({info['size_bytes'] / 1024:.0f} KB)")


if __name__ == "__main__":
    sys.exit(main() or 0)
