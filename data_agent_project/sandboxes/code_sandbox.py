import ast
import re
import pickle
from typing import Any, Dict
from models.execution_results import PythonExecutionResult
import os,signal,subprocess,tempfile,sys

class SecurityException(Exception):
    """Custom exception for AST security violations."""
    pass


# def _worker(code: str, state_bytes: bytes, result_queue: mp.Queue) -> None:
#     """
#     Runs INSIDE the child process. Completely separate memory space
#     from your main app.
#     """
#     start_time=time.perf_counter()
#     output_buffer = io.StringIO()
#     try:
#         state = pickle.loads(state_bytes)
#         state.setdefault("pd", pd) 
#         with contextlib.redirect_stdout(output_buffer):
#             exec(code, state)

#         # Only keep picklable, "data-like" values before sending state back.
#         # Modules/functions the code may have imported aren't picklable
#         # and aren't state we care about persisting anyway.
#         clean_state = {}
#         state.pop("df",None)
#         for k, v in state.items():
#             if k == "__builtins__":
#                 continue
#             try:
#                 pickle.dumps(v)
#                 clean_state[k] = v
#             except Exception as e:
#                 continue

#         try:
#             state_blob = pickle.dumps(clean_state)   # the put payload can fail here
#         except Exception:
#             raise  

#         execution_time_ms = (time.perf_counter() - start_time) * 1000
#         result_queue.put(("success", output_buffer.getvalue(), state_blob,execution_time_ms))
#     except Exception:
#         execution_time_ms = (time.perf_counter() - start_time) * 1000
#         result_queue.put(("error", traceback.format_exc(), None,execution_time_ms))

class CodeSandbox:
    BANNED_IMPORTS = {"os", "sys", "subprocess", "shutil", "requests", "socket","pathlib"}
    BANNED_FUNCTIONS = {"eval", "exec", "open", "compile","__import__"}

    @staticmethod
    def clean_code(raw_code: str) -> str:
        cleaned = re.sub(r"```python\s*", "", raw_code)
        return re.sub(r"```\s*$", "", cleaned).strip()

    @classmethod
    def verify_safety(cls, code_str: str) -> None:
        try:
            tree = ast.parse(code_str)
        except SyntaxError:
            return

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in cls.BANNED_IMPORTS:
                        raise SecurityException(f"Banned library '{alias.name}' detected.")
            elif isinstance(node, ast.ImportFrom):
                if node.module in cls.BANNED_IMPORTS:
                    raise SecurityException(f"Banned library '{node.module}' detected.")
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in cls.BANNED_FUNCTIONS:
                    raise SecurityException(f"Banned function '{node.func.id}()' detected.")



    @classmethod
    def execute(cls, code: str, global_vars: Dict[str, Any], timeout: int = 10) -> PythonExecutionResult:
        """
        Executes against an isolated candidate state.

        Does not modify global_vars.
        Successful execution returns candidate_state for later approval.
        """

        sanitized = cls.clean_code(code)

        try:
            cls.verify_safety(sanitized)

        except SecurityException as e:
            return PythonExecutionResult.failure(
                error_message=f"Security Issue: {e}"
            )

        except SyntaxError as e:
            return PythonExecutionResult.failure(
                error_message=f"Syntax Error: {e}"
            )

        try:
            payload_bytes=pickle.dumps({"code":sanitized,"global_vars":global_vars})
            # state_bytes = pickle.dumps(global_vars)
        except Exception as e:
            return PythonExecutionResult.failure(
                error_message=f"Possible Serialization Issue: {e}"
            )

        in_path=""
        out_path=""
        try:
            with tempfile.NamedTemporaryFile(delete=False,suffix=".pkl") as in_file:
                in_file.write(payload_bytes)
                in_path=in_file.name

            with tempfile.NamedTemporaryFile(delete=False,suffix=".pkl") as out_file:
                out_path=out_file.name


            runner_path=os.path.join(os.path.dirname(__file__),"_worker_runner.py")


            proc=subprocess.Popen([sys.executable,runner_path,in_path,out_path],stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                  text=True,start_new_session=(os.name=="posix"),)


            try:
                _, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                if os.name == "posix":
                    try:
                        pgid = os.getpgid(proc.pid)
                        os.killpg(pgid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    proc.kill()
                proc.communicate()
                return PythonExecutionResult.failure(
                    error_message=f"Execution timed out after {timeout} seconds.",
                    execution_time_ms=timeout * 1000,
                )

            if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
                    stderr_snippet = (stderr or "").strip()[:500]
                    return PythonExecutionResult.failure(
                        error_message=(
                            f"Worker crashed (exit code {proc.returncode}): {stderr_snippet}"
                            ),
                            execution_time_ms=timeout * 1000,
                        )
            with open(out_path, "rb") as f:
                    res = pickle.load(f)

            if res["status"] == "error":
                return PythonExecutionResult.failure(
                    error_message=res["payload"],
                    execution_time_ms=res["ms"],
                )
            candidate_state = pickle.loads(res["state"]) if res["state"] else {}
            return PythonExecutionResult.ok(
                    result=res["payload"],
                    execution_time_ms=res["ms"],
                    candidate_state=candidate_state,
                )

        except subprocess.TimeoutExpired:
            return PythonExecutionResult.failure(
                error_message=f"Execution timed out after {timeout} seconds.",
                execution_time_ms=timeout * 1000,
            )
        except Exception as e:
            return PythonExecutionResult.failure(
                error_message=f"Sandbox execution failure: {e}"
            )
        finally:
            for path in (in_path, out_path):
                if path:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass