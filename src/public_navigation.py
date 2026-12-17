"""仅在当前作品的主文档确实中断时，报告浏览器连接故障。"""
from urllib.parse import urlsplit
from common import AppError


NETWORK = {
    'net::ERR_CONNECTION_CLOSED', 'net::ERR_CONNECTION_RESET',
    'net::ERR_CONNECTION_ABORTED', 'net::ERR_CONNECTION_TIMED_OUT',
    'net::ERR_TIMED_OUT', 'net::ERR_INTERNET_DISCONNECTED',
    'net::ERR_NETWORK_CHANGED',
}


def check_page_connection(result, url):
    if (result.get('blocked') or result.get('blocked_status') or result.get('certificate_error')
            or result.get('access_gate') or result.get('video_unavailable') or result.get('cancelled')):
        return
    problem = result.get('main_navigation_error')
    if not problem:
        # 兼容未单列最终导航错误的记录。其他页面、脚本、统计请求都不能证明本页失败。
        snapshot = result.get('snapshot') or {}
        if result.get('main_status') or not str(snapshot.get('url','')).startswith('chrome-error://'):
            return
        request = urlsplit(url)
        problem = next((item.get('error') for item in reversed(result.get('failed_requests') or [])
                        if item.get('type', 'document') == 'document' and item.get('host') == request.hostname
                        and item.get('path') == request.path), None)
    if problem not in NETWORK:
        return
    timed = problem.endswith('TIMED_OUT')
    message = '读取作品页面超时。' if timed else '读取作品页面时连接已中断。'
    error = AppError(message+'请等网络恢复后，在任务中心重试此链接。', problem)
    error.code = 'timeout' if timed else 'connection_error'
    raise error
