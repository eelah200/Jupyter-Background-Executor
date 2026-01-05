import json
import os
import subprocess
import sys
import time
import signal  # [추가] 프로세스 종료(SIGKILL)를 위해 필수!
import tornado
from jupyter_server.base.handlers import JupyterHandler
from jupyter_server.utils import url_path_join

# =========================================================
# [6-1 수정] 배포를 위한 안전한 경로 설정
# =========================================================

# 1. 패키지 설치 위치 (worker.py 코드를 찾기 위함 - Read Only)
# 현재 파일(handlers.py)이 있는 곳에서 worker.py를 찾습니다.
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKER_SCRIPT = os.path.join(PACKAGE_DIR, 'worker.py')

# 2. 데이터 저장 위치 (사용자 홈 디렉터리 - Read/Write 가능)
# 예: /home/user/.jupyter_background_executor/ (숨김 폴더로 생성)
DATA_DIR = os.path.join(os.path.expanduser("~"), ".jupyter_background_executor")
SCRIPTS_DIR = os.path.join(DATA_DIR, 'scripts')
LOGS_DIR = os.path.join(DATA_DIR, 'logs')

# 3. 통신 파일 경로 (DATA_DIR 기준)
COMMAND_FILE = os.path.join(SCRIPTS_DIR, 'command.py')
WORKER_PID_FILE = os.path.join(LOGS_DIR, 'worker.json')
SESSION_LOG = os.path.join(LOGS_DIR, 'session.log')

# 폴더가 없으면 자동 생성 (홈 디렉터리라 권한 문제 없음)
os.makedirs(SCRIPTS_DIR, exist_ok=True)
os.makedirs(LOGS_DIR, exist_ok=True)

# ---------------------------------------------------------
# [RouteHandler] 실행 및 로그 조회 (사용자님 코드 100% 유지)
# ---------------------------------------------------------
class RouteHandler(JupyterHandler):
    @tornado.web.authenticated
    def get(self):
        # ... (사용자님의 기존 get 코드와 동일) ...
        cursor_arg = self.get_argument("cursor", None)
        
        # A. 로그 읽기
        if cursor_arg is not None:
            try:
                cursor = int(cursor_arg)
            except ValueError:
                cursor = 0
            content = ""
            next_cursor = cursor
            if os.path.exists(SESSION_LOG):
                try:
                    with open(SESSION_LOG, 'r', encoding='utf-8', errors='replace') as f:
                        f.seek(cursor)
                        content = f.read()
                        next_cursor = f.tell()
                except Exception as e:
                    print(f"Error reading log: {e}")
            self.finish(json.dumps({"content": content, "next_cursor": next_cursor}))
            return

        # B. 상태 확인
        worker_info = {"status": "stopped", "path": None}
        if os.path.exists(WORKER_PID_FILE):
            try:
                with open(WORKER_PID_FILE, 'r') as f:
                    data = json.load(f)
                    pid = data.get('pid')
                    try:
                        os.kill(pid, 0)
                        worker_info = data
                        worker_info["status"] = "running"
                    except OSError:
                        pass
            except:
                pass
        self.finish(json.dumps(worker_info))

    @tornado.web.authenticated
    def post(self):
        # ... (사용자님의 기존 post 코드와 동일) ...
        input_data = self.get_json_body()
        code_to_run = input_data.get("code", "")
        notebook_path_relative = input_data.get("path", "")
        cell_id = input_data.get("cell_id", "unknown")
        
        if not code_to_run:
            self.finish(json.dumps({"status": "error", "message": "No code provided"}))
            return

        server_root = self.settings.get('server_root_dir', os.getcwd())
        if notebook_path_relative:
            notebook_dir = os.path.dirname(notebook_path_relative)
            execution_cwd = os.path.join(server_root, notebook_dir)
        else:
            execution_cwd = server_root
        if not os.path.exists(execution_cwd):
            execution_cwd = os.path.expanduser("~")

        # Worker 확인 및 실행 로직
        worker_pid = None
        if os.path.exists(WORKER_PID_FILE):
            try:
                with open(WORKER_PID_FILE, 'r') as f:
                    data = json.load(f)
                    worker_pid = data.get('pid')
            except:
                worker_pid = None
        
        is_running = False
        if worker_pid:
            try:
                os.kill(worker_pid, 0)
                is_running = True
            except OSError:
                is_running = False

        if not is_running:
            print("--- Starting New Persistent Worker ---")
            kwargs = {}
            if sys.platform == 'win32':
                kwargs['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                kwargs['start_new_session'] = True

            if os.path.exists(COMMAND_FILE):
                try:
                    os.remove(COMMAND_FILE)
                    print("[System] Old command file removed.")
                except Exception as e:
                    print(f"[Warning] Failed to remove old command file: {e}")
            worker_pid = None

            proc = subprocess.Popen(
                [sys.executable, WORKER_SCRIPT],
                cwd=os.path.expanduser("~"),
                **kwargs
            )
            with open(WORKER_PID_FILE, 'w') as f:
                json.dump({
                    'pid': proc.pid,
                    'status': 'running',
                    'path': notebook_path_relative
                }, f)
            time.sleep(1)

        # 명령 전달
        full_code_payload = (
            f"import os\n"
            f"try:\n"
            f"    os.chdir(r'{execution_cwd}')\n"
            f"except Exception as e:\n"
            f"    print(f'Warning: Could not change directory to {execution_cwd}')\n"
            f"\n"
            f"{code_to_run}"
        )
        command_payload = {"code": full_code_payload, "cell_id": cell_id}
        with open(COMMAND_FILE, "w", encoding="utf-8") as f:
            json.dump(command_payload, f)

        current_cursor = 0
        if os.path.exists(SESSION_LOG):
            current_cursor = os.path.getsize(SESSION_LOG)

        self.finish(json.dumps({
            "status": "success",
            "message": "Code sent!",
            "log_path": SESSION_LOG,
            "cwd": execution_cwd,
            "start_cursor": current_cursor
        }))

# ---------------------------------------------------------
# [신규 추가] 5-1) 중단(Kill) 핸들러
# 교육용 코드의 'dict' 방식 대신, 'worker.json' 방식을 사용합니다.
# ---------------------------------------------------------
class StopHandler(JupyterHandler):
    @tornado.web.authenticated
    def post(self):
        # 1. 파일에서 실행 중인 PID 확인
        if os.path.exists(WORKER_PID_FILE):
            try:
                with open(WORKER_PID_FILE, 'r') as f:
                    data = json.load(f)
                    pid = data.get('pid')

                # 2. 프로세스 강제 종료 (SIGKILL)
                if pid:
                    try:
                        os.kill(pid, signal.SIGKILL)
                        print(f"[System] Worker (PID {pid}) killed by user.")
                    except ProcessLookupError:
                        print(f"[System] Worker (PID {pid}) already dead.")
                    except Exception as e:
                        print(f"[Error] Kill failed: {e}")

                # 3. 흔적 지우기 (파일 삭제) - 중요!
                # 그래야 RouteHandler가 다음에 "어? 죽었네?" 하고 새로 켭니다.
                os.remove(WORKER_PID_FILE)
                
                self.finish(json.dumps({"status": "killed", "message": "Stopped successfully"}))

            except Exception as e:
                self.set_status(500)
                self.finish(json.dumps({"status": "error", "message": str(e)}))
        else:
            self.finish(json.dumps({"status": "no_process", "message": "No active process"}))

# ---------------------------------------------------------
# [신규] 5-2) 중단(Interrupt) 핸들러 (노란 버튼용)
# ---------------------------------------------------------
class InterruptHandler(JupyterHandler):
    @tornado.web.authenticated
    def post(self):
        # 1. 파일에서 PID 확인
        if os.path.exists(WORKER_PID_FILE):
            try:
                with open(WORKER_PID_FILE, 'r') as f:
                    data = json.load(f)
                    pid = data.get('pid')

                if pid:
                    # [핵심] SIGKILL(사살)이 아니라 SIGINT(찌르기)를 보냅니다.
                    # 파일(worker.json)은 지우지 않습니다! (프로세스 유지)
                    try:
                        os.kill(pid, signal.SIGINT)
                        print(f"[System] Sent SIGINT to Worker (PID {pid})")
                        self.finish(json.dumps({"status": "interrupted", "message": "Interrupt signal sent."}))
                    except ProcessLookupError:
                        self.finish(json.dumps({"status": "already_dead", "message": "Process not found."}))
                else:
                    self.finish(json.dumps({"status": "no_pid", "message": "PID not found."}))

            except Exception as e:
                self.set_status(500)
                self.finish(json.dumps({"status": "error", "message": str(e)}))
        else:
            self.finish(json.dumps({"status": "no_process", "message": "No active process"}))

# ---------------------------------------------------------
# URL 라우팅 설정
# ---------------------------------------------------------
def setup_handlers(web_app):
    host_pattern = ".*$"
    base_url = web_app.settings["base_url"]

    # ------------------------------------------------------------------
    # [해결책] 정규식(Regex)을 버리고, 로그에 찍힌 그대로 문자열로 등록합니다.
    # 프론트엔드가 'get-example'을 찾고 있으므로, 우리도 'get-example'을 열어줍니다.
    # ------------------------------------------------------------------

    # 1. 프론트엔드가 요청하는 정확한 주소 (하이픈 + get-example)
    # 로그: GET /jupyter-background-executor/get-example
    route_pattern = url_path_join(base_url, "jupyter-background-executor", "get-example")

    # 2. 중단 기능 (하이픈 + stop)
    stop_pattern = url_path_join(base_url, "jupyter-background-executor", "stop")

    # 3. 인터럽트 기능 (하이픈 + interrupt)
    interrupt_pattern = url_path_join(base_url, "jupyter-background-executor", "interrupt")

    # ------------------------------------------------------------------
    # 혹시 모를 상황 대비 (언더바 버전도 명시적 문자열로 등록)
    # ------------------------------------------------------------------
    route_underscore = url_path_join(base_url, "jupyter_background_executor", "get-example")
    stop_underscore = url_path_join(base_url, "jupyter_background_executor", "stop")
    interrupt_underscore = url_path_join(base_url, "jupyter_background_executor", "interrupt")

    handlers = [
        (route_pattern, RouteHandler),
        (stop_pattern, StopHandler),
        (interrupt_pattern, InterruptHandler),

        # 언더바 버전 백업
        (route_underscore, RouteHandler),
        (stop_underscore, StopHandler),
        (interrupt_underscore, InterruptHandler),
    ]

    # 디버깅을 위해 등록되는 URL을 서버 로그에 출력
    print(f"--- [DEBUG] Registering Handler URL: {route_pattern} ---")

    web_app.add_handlers(host_pattern, handlers)
