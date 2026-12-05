import contextlib
import io
import pickle
import sys
import time
import traceback


def format_short_error(exc: BaseException) -> str:
    """Return a concise 'ExceptionType: message' string without noisy spawn frames."""
    message = str(exc).strip()
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


def main() -> None:
    in_path, out_path = sys.argv[1], sys.argv[2]
    start = time.perf_counter()

    with open(in_path, "rb") as f:
        payload = pickle.load(f)

    code: str = payload["code"]
    # Copy global_vars so changes inside exec do not mutate the caller's dict.
    state: dict = dict(payload["global_vars"])

    out = {
        "status": "error",
        "payload": None,
        "state": None,
        "ms": 0.0,
    }

    try:
        stdout_buffer = io.StringIO()
        with contextlib.redirect_stdout(stdout_buffer):
            exec(code, state)

        # Remove large/non-persisted objects before serializing state back.
        state.pop("df", None)
        clean_state = {}
        for key, value in state.items():
            if key == "__builtins__":
                continue
            try:
                pickle.dumps(value)
                clean_state[key] = value
            except Exception:
                # Skip unpicklable objects (modules, functions, open handles).
                continue

        out = {
            "status": "success",
            "payload": stdout_buffer.getvalue().strip(),
            "state": pickle.dumps(clean_state),
            "ms": (time.perf_counter() - start) * 1000,
        }
    except Exception as exc:
        # Keep the full traceback only if needed for debugging; return concise error by default.
        _ = traceback.format_exc()
        out = {
            "status": "error",
            "payload": format_short_error(exc),
            "state": None,
            "ms": (time.perf_counter() - start) * 1000,
        }

    with open(out_path, "wb") as f:
        pickle.dump(out, f)


if __name__ == "__main__":
    main()