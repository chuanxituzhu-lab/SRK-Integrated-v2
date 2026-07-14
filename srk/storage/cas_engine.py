"""
srk/storage/cas_engine.py

对应 RFC-011 §3。

修复说明：参考实现中的ContentAddressableStorage只有__init__（建目录），
没有put/get方法——名字叫"内容寻址存储"，实际上什么都不存、什么都取不出来。
本文件是真正实现put/get，且读取时做完整性校验（RFC-011 §3.2第3步）。
"""

import os
import hashlib


class CASIntegrityError(Exception):
    """读取时哈希比对不一致，说明内容在磁盘上被篡改或损坏"""
    pass


class ContentAddressableStorage:
    def __init__(self, db_path=".srk_data/objects"):
        self.db_path = db_path
        os.makedirs(self.db_path, exist_ok=True)

    def _path_for_hash(self, content_hash: str) -> str:
        subdir = os.path.join(self.db_path, content_hash[:2])
        os.makedirs(subdir, exist_ok=True)
        return os.path.join(subdir, content_hash[2:])

    def put(self, content: bytes) -> str:
        """写入内容，返回其SHA-256哈希作为地址；已存在则直接复用，不重复写入（自动去重）"""
        content_hash = hashlib.sha256(content).hexdigest()
        path = self._path_for_hash(content_hash)
        if not os.path.exists(path):
            with open(path, "wb") as f:
                f.write(content)
        return content_hash

    def get(self, content_hash: str) -> bytes:
        """读取内容，并重新计算哈希与请求的地址比对，不一致则拒绝返回（RFC-011 §3.2）"""
        path = self._path_for_hash(content_hash)
        if not os.path.exists(path):
            raise FileNotFoundError(f"CAS中不存在哈希为{content_hash}的对象")
        with open(path, "rb") as f:
            content = f.read()
        actual_hash = hashlib.sha256(content).hexdigest()
        if actual_hash != content_hash:
            raise CASIntegrityError(
                f"完整性校验失败：请求哈希={content_hash}，实际内容哈希={actual_hash}，"
                f"该对象可能已被篡改或存储损坏，拒绝返回。"
            )
        return content

    def exists(self, content_hash: str) -> bool:
        return os.path.exists(self._path_for_hash(content_hash))
