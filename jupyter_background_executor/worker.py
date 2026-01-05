import time
import os
import sys
import traceback
import ast
import json

# =========================================================
# [6-1 수정] handlers.py와 동일한 데이터 경로 설정
# =========================================================
DATA_DIR = os.path.join(os.path.expanduser("~"), ".jupyter_background_executor")
SCRIPTS_DIR = os.path.join(DATA_DIR, 'scripts')
LOGS_DIR = os.path.join(DATA_DIR, 'logs')

COMMAND_FILE = os.path.join(SCRIPTS_DIR, 'command.py')
LOG_FILE = os.path.join(LOGS_DIR, 'session.log')

# 워커가 독립 실행될 때도 폴더 확인
os.makedirs(SCRIPTS_DIR, exist_ok=True)
os.makedirs(LOGS_DIR, exist_ok=True)
# =========================================================

def _auto_display(obj):
    if obj is not None:
        print(obj)

global_context = {
    '_auto_display': _auto_display
}

class FileLogger:
    def __init__(self, file_handle):
        self.file = file_handle

    def write(self, message):
        self.file.write(message)
        self.file.flush() 

    def flush(self):
        self.file.flush()

def run_worker():
    with open(LOG_FILE, "a", encoding="utf-8", buffering=1) as log_file:

        stream_logger = FileLogger(log_file)
        stream_logger.write(f"\n=== [Worker Started] PID: {os.getpid()} Time: {time.ctime()} ===\n")

        while True:
            # [수정 핵심] try-except 블록을 while문 바로 아래로 넓혔습니다.
            # 이제 sleep 중에 인터럽트가 와도 죽지 않습니다.
            try:
                if os.path.exists(COMMAND_FILE):
                    time.sleep(0.1) 

                    code = ""
                    cell_id = "unknown"

                    try:
                        with open(COMMAND_FILE, "r", encoding="utf-8") as f:
                            file_content = f.read()
                            try:
                                data = json.loads(file_content)
                                code = data.get("code", "")
                                cell_id = data.get("cell_id", "unknown")
                            except json.JSONDecodeError:
                                code = file_content
                    except FileNotFoundError:
                        continue

                    # ID 태그 기록
                    stream_logger.write(f"\n--- [Cell Execution Start ID: {cell_id}] ---\n")

                    original_stdout = sys.stdout
                    original_stderr = sys.stderr
                    sys.stdout = stream_logger
                    sys.stderr = stream_logger

                    try:
                        # 코드 실행 로직
                        tree = ast.parse(code)
                        if tree.body and isinstance(tree.body[-1], ast.Expr):
                            last_node = tree.body[-1]
                            call_node = ast.Call(
                                func=ast.Name(id='_auto_display', ctx=ast.Load()),
                                args=[last_node.value],
                                keywords=[]
                            )
                            tree.body[-1] = ast.Expr(value=call_node)
                            ast.fix_missing_locations(tree)

                        compiled_code = compile(tree, filename="<string>", mode="exec")
                        exec(compiled_code, global_context)

                        sys.stdout.write("\n--- [Cell Execution Finish] ---\n")

                    # [내부 실행 중 인터럽트]
                    except KeyboardInterrupt:
                        sys.stdout.write("\n\n--- [Cell Execution Interrupted by User] ---\n")
                    
                    except Exception:
                        traceback.print_exc()

                    finally:
                        sys.stdout = original_stdout
                        sys.stderr = original_stderr
                        
                        # 명령 파일 삭제
                        if os.path.exists(COMMAND_FILE):
                            try:
                                os.remove(COMMAND_FILE)
                            except:
                                pass
                
                # [위치 이동] sleep을 try 블록 안으로 넣었습니다.
                time.sleep(0.5)

            # [외부 대기 중 인터럽트] 
            # sleep 중에 노란 버튼을 눌러도 여기서 잡히므로 죽지 않고 다시 while 루프를 돕니다.
            except KeyboardInterrupt:
                stream_logger.write("\n[System] Interrupted while idle. Ready for next command.\n")
                continue

            except Exception as e:
                stream_logger.write(f"Worker System Error: {str(e)}\n")
                time.sleep(1)

if __name__ == "__main__":
    run_worker()
