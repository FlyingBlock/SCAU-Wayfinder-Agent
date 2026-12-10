"""组装根：本项目唯一创建服务、装配路由、启动传输层的地方。

- :func:`build_services`：把 ``Settings`` 交给 :class:`wayfinder.services.Services`；
- :func:`build_application`：把服务交给 ``api.registry`` 生成路由表；
- :func:`run_web`：启动 HTTP 传输层。

这里只做启动装配与启动信息统计，不写业务规则，也不拼 HTML。``main.py`` 只保留入口分发。
"""
from __future__ import annotations

import sys
import webbrowser

from .api.registry import build_router
from .core.config import SETTINGS, Settings
from .protocol.http import Router
from .server.http import port_free, serve
from .services import Services


def build_services(settings: Settings | None = None) -> Services:
    """创建一次运行所需的服务容器；测试可传入自定义 Settings。"""
    return Services(settings or SETTINGS)


def build_application(settings: Settings | None = None) -> tuple[Services, Router]:
    """服务上下文 → (服务, 路由表)。"""
    services = build_services(settings)
    return services, build_router(services)


def run_web(host: str = "127.0.0.1", port: int = 8848,
            open_browser: bool = True, settings: Settings | None = None,
            tray: bool | None = None) -> int:
    """启动 Web 服务（静态前端 + JSON/SSE API）。

    ``tray`` 默认 ``None``：在 Windows 上自动以无控制台托盘模式运行；
    传 ``False`` 时回到前台控制台模式。
    """
    use_tray = (sys.platform == "win32") if tray is None else bool(tray)

    if use_tray and sys.platform == "win32":
        from .server.tray import (
            ensure_windowless_stdio,
            is_windowless_python,
            spawn_tray_background,
        )

        # 从控制台 python.exe 启动且未显式要求当前进程跑托盘时，派生无窗口 pythonw.exe 进程
        if tray is None and not is_windowless_python():
            url = f"http://{host}:{port}/"
            if not port_free(host, port):
                if open_browser:
                    webbrowser.open(url)
                print(f"SCAU Wayfinder 已在运行： {url}")
                return 0
            ok, msg = spawn_tray_background(host, port, open_browser=open_browser)
            if ok:
                print(f"SCAU Wayfinder 已在系统托盘后台运行： {msg}")
                print("  右键托盘图标可选择「打开页面」或「退出服务」。")
                return 0
            print(f"[提示] 无法切换无窗口进程（{msg}），在当前进程启动托盘。", file=sys.stderr)

        ensure_windowless_stdio()

    services, router = build_application(settings)
    st = services.settings
    try:
        store = services.store()
        try:
            articles = store.count_articles()
        finally:
            store.close()
    except Exception:  # noqa: BLE001 - 库还没建时也能启动
        articles = 0
    print(f"  库文件   : {st.crawl.db_path}（{articles} 篇）")
    print(f"  LLM      : {st.llm.model} "
          f"({'已配置' if st.llm.configured else '未配置'})")
    print(f"  公网搜索 : {st.search.provider}")
    print(f"  接口     : {len(router.paths())} 条")
    return serve(router, host=host, port=port, open_browser=open_browser, tray=use_tray)
