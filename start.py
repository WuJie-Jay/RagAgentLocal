"""
一键启动脚本：同时启动 FastAPI 后端 + Streamlit 前端
自动等待后端就绪后再打开前端，避免启动即连接失败
"""
import subprocess
import sys
import os
import time
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)

API_URL = "http://localhost:8001/health"
MAX_WAIT = 120  # 最多等待120秒：首次启动需加载 torch 与精排模型，实测 30-35 秒，留足余量


def wait_for_api():
    """等待后端服务就绪（静默轮询，不打印读秒）"""
    print("⏳ 等待后端服务启动...")
    for _ in range(MAX_WAIT):
        try:
            resp = requests.get(API_URL, timeout=1)
            if resp.status_code == 200:
                print("✅ 后端服务启动成功")
                return True
        except Exception:
            pass
        time.sleep(1)
    print("❌ 后端服务启动超时，请检查端口是否被占用")
    return False


def main():
    print("=" * 60)
    print("  企业级智能知识库 Agent 系统 - 一键启动")
    print("=" * 60)
    print("[1/3] 启动后端 API 服务 (端口 8001)...")

    # 启动后端，日志直接输出到当前终端
    api_process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8001"],
        stdout=None,
        stderr=subprocess.STDOUT
    )

    # 等待后端就绪
    if not wait_for_api():
        api_process.terminate()
        input("按回车键退出...")
        sys.exit(1)

    print("[2/3] 启动 Streamlit 前端界面...")
    streamlit_process = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", "app/streamlit_app.py", "--server.port", "8501"],
        stdout=None,
        stderr=subprocess.STDOUT
    )

    print("[3/3] 所有服务启动完成")
    print("✅ 前端地址：http://localhost:8501")
    print("✅ 后端文档：http://localhost:8001/docs")
    print("⚠️  关闭本窗口将停止所有服务")
    print("=" * 60)

    # 等待前端进程结束
    streamlit_process.wait()
    api_process.terminate()


if __name__ == "__main__":
    main()
