"""为单次公开网页读取启动独立浏览器，随任务取消或超时回收进程树。"""
import json
import os
import subprocess
import tempfile
import time

from common import AppError, ROOT
from process_scope import ProcessScope


def observe_with_edge(script, url, ctx, direct, *, timeout=64):
    tools = ROOT / "tools"
    node, helper = tools / "node.exe", tools / script
    if not node.is_file() or not helper.is_file():
        raise AppError("缺少随包的网页播放组件，请完整解压便携包。")
    args = [str(node), str(helper), url, "direct" if direct else "system"]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with tempfile.TemporaryDirectory(prefix="public-video-", ignore_cleanup_errors=True) as temp:
        env = {**os.environ, "TEMP": temp, "TMP": temp, "TMPDIR": temp}
        with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env=env, creationflags=flags) as child:
            scope = None
            try:
                scope = ProcessScope(child)
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    ctx.check_cancel()
                    try:
                        raw, _ = child.communicate(timeout=.25)
                        break
                    except subprocess.TimeoutExpired:
                        continue
                else:
                    return {"error": "connection_error"}
            finally:
                if scope:
                    scope.close()
                if child.poll() is None:
                    child.kill()
                    child.wait()
    if child.returncode or not raw or len(raw) > 2_000_000:
        return {"error": "connection_error"}
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeError):
        return {"error": "connection_error"}
    return result if isinstance(result, dict) else {"error": "connection_error"}
