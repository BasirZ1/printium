import multiprocessing
import time


def _dispatch(connection, printer, document):
    from printing import print_document
    try:
        def boundary():
            connection.send(("dispatch", ""))
            if connection.recv() != "continue":
                raise RuntimeError("Dispatch cancelled")
        print_document(printer, document, boundary)
        connection.send(("done", ""))
    except Exception as error:
        connection.send(("error", str(error)))
    finally:
        connection.close()


def submission_timeout(document):
    pages = len(document.get('pages', [])) * document.get('copies', 1)
    size = sum(len(page) for page in document.get('pages', [])) * document.get('copies', 1)
    return min(1800, max(120, 60 + pages * 15 + size / 262144))


def print_document(printer, document, before_dispatch, timeout=None):
    # Drivers can block inside native code; a separate process provides a real timeout boundary.
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_dispatch, args=(child, printer, document), daemon=True)
    process.start()
    child.close()
    deadline = time.monotonic() + (submission_timeout(document) if timeout is None else timeout)
    try:
        while time.monotonic() < deadline:
            if parent.poll(min(.1, max(0, deadline - time.monotonic()))):
                try:
                    state, detail = parent.recv()
                except EOFError:
                    raise RuntimeError("Printer process stopped unexpectedly. Check the printer.")
                if state == "dispatch":
                    before_dispatch()
                    parent.send("continue")
                elif state == "done":
                    return
                else:
                    raise RuntimeError(detail)
            # A child may exit just after sending its final result. Drain it before declaring failure.
            if not process.is_alive() and not parent.poll():
                raise RuntimeError("Printer process stopped unexpectedly. Check the printer.")
        raise TimeoutError("Printer operation timed out. Check the printer before retrying.")
    finally:
        if process.is_alive(): process.terminate()
        process.join(5)
        parent.close()
