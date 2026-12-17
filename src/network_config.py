"""补齐 Windows 代理发现；NO_PROXY 是绕过名单，不应单独遮蔽系统代理。"""
import os
import urllib.request


def configure_network():
    # 显式环境代理（包括设为空值以禁用）优先；绝不改写全局 Windows 配置。
    if os.name != 'nt':
        return
    explicit = {key.lower() for key in os.environ}
    if explicit.intersection({'http_proxy', 'https_proxy', 'all_proxy'}):
        return
    try:
        proxies = urllib.request.getproxies_registry()
    except OSError:
        return
    for scheme in ('http', 'https'):
        value = proxies.get(scheme)
        if value:
            os.environ[scheme.upper()+'_PROXY'] = value
    # 保留已有 NO_PROXY；未配置时沿用系统的绕过名单（若 API 提供）。
    if not any(key.lower() == 'no_proxy' for key in os.environ) and proxies.get('no'):
        os.environ['NO_PROXY'] = proxies['no']
