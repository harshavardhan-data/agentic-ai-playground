import re, time, traceback, multiprocessing as mp,os,signal
from queue import Empty
from urllib.parse import urlparse
from sqlalchemy import create_engine, text
from core.logger import get_logger
from models.execution_results import SqlExecutionResult


logger=get_logger(__name__)

class SqlSecurityException(Exception):
    pass


def _worker(query: str, dsn: str, max_rows: int, result_queue: mp.Queue) -> None:
    start = time.perf_counter()
    try:
        engine = create_engine(dsn)
        with engine.connect() as conn:
            cur = conn.execute(text(query))
            cols = list(cur.keys())
            rows = cur.fetchmany(max_rows)                          
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        result_queue.put(SqlExecutionResult.ok(columns=cols, rows=[tuple(r) for r in rows],
                                               rows_returned=len(rows), execution_time_ms=elapsed))
    except Exception as e:
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        logger.exception("SQL sandbox error", extra={"extra_data": {"traceback": traceback.format_exc()}})
        result_queue.put(SqlExecutionResult.failure(error_message=str(e), execution_time_ms=elapsed))

class SqlSandbox:
    BANNED_KEYWORDS = {
        "insert", "update", "delete", "drop", "alter",
        "create", "attach", "detach", "vacuum",
    }


    @staticmethod
    def normalize_query(query:str) -> str:
        return query.strip().rstrip(";").strip()

    @staticmethod
    def inject_limit(query:str,max_rows:int):
        return f"SELECT * FROM ({query}) AS _q LIMIT {max_rows}"

    @classmethod
    def verify_safety(cls, query: str) -> None:
        normalized = cls.normalize_query(query).lower()
        if not (normalized.startswith("select") or normalized.startswith("with")):
            raise SqlSecurityException("Only SELECT statements (including WITH/CTE) are permitted.")
        for word in cls.BANNED_KEYWORDS:
            if re.search(rf"\b{word}\b", normalized):
                raise SqlSecurityException(f"Banned keyword '{word}' detected.")

    
    @classmethod
    def execute(cls, query: str, db_ref: str, max_rows: int = 50, timeout: int = 5) -> SqlExecutionResult:
        cleaned = cls.normalize_query(query)
        try:
            cls.verify_safety(cleaned)
        except SqlSecurityException as e:
            return SqlExecutionResult.failure(error_message="Security Issue")
        except Exception as e:
            return SqlExecutionResult.failure(error_message=str(e))

        cleaned=cls.inject_limit(cleaned,max_rows)
        
        result_queue: mp.Queue = mp.Queue()
        proc = mp.Process(target=_worker, args=(cleaned, db_ref, max_rows, result_queue))
        proc.daemon=True
        try:
            proc.start()
            proc.join(timeout)

            if proc.is_alive():
                if os.name == "posix":
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    proc.terminate()
                
                proc.join()
                return SqlExecutionResult.failure(f"Query timed out after {timeout} seconds. (Possible infinite loop.)",execution_time_ms=timeout*1000)

            try:
                result:SqlExecutionResult = result_queue.get(timeout=1)
            except Empty:
                return SqlExecutionResult.failure(error_message="Execution sub-process terminated without returning data.",execution_time_ms=timeout*1000)
                
            return result
        except Exception as e:
            return SqlExecutionResult.failure(
                error_message=f"Sandbox execution failure: {e}"
            )
            
        finally:
            result_queue.close()


