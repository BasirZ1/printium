import threading
from uuid import uuid4

from client import ApiError
from printing import Journal
from dispatch import print_document
from paper import paper_ready, paper_size


POLL_INTERVAL = 5


class Worker:
    def __init__(self, client, settings, events):
        self.client = client
        self.settings = dict(settings)
        self.events = events
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.last_jobs = None
        self.last_paper = None
        self.paused = threading.Event()
        self.paused.set()
        self.dispatch_lock = threading.Lock()
        self.journal = Journal()
        self.blocked_paper = set()
        self.active_job = None
        self.dispatch_thread = None
        self.scope = f"{client.server}:{client.tenant}"
        self.thread = threading.Thread(target=self.run, daemon=True)

    def emit(self, kind, value):
        self.events.put((kind, value))

    def acknowledge(self, job_id, token, state, detail=""):
        body = {"clientId": self.settings["clientId"], "claimToken": token, "state": state, "detail": detail[:500]}
        result = self.client.request('POST', f'printium/jobs/{job_id}/result', body)
        self.emit('job_update', {**result, 'localOutcome': False})
        self.journal.put(self.scope, job_id, token, 'acknowledged', f'{state}: {detail}')

    def recover(self):
        for attempt in self.journal.pending(self.scope):
            if attempt['id'] == self.active_job or attempt['state'] == 'claiming':
                continue
            state = "review" if attempt["state"] == "dispatching" else attempt["state"]
            try:
                self.acknowledge(attempt["id"], attempt["token"], state, attempt["detail"] or
                                 "Printium stopped during submission. Check the printer before retrying.")
            except ApiError as error:
                if error.status in (404, 409):
                    if error.status == 409:
                        try:
                            current = self.client.request('GET', f"printium/jobs/{attempt['id']}")
                            self.emit('job_update', {**current, 'localOutcome': False})
                        except Exception as lookup_error:
                            self.emit('log', f"Could not refresh changed print job: {lookup_error}")
                    self.journal.put(self.scope, attempt["id"], attempt["token"], "acknowledged")
                else:
                    raise

    def process(self, job):
        job_id = job["id"]
        if not paper_ready(self.settings, job):
            if job_id not in self.blocked_paper:
                self.blocked_paper.add(job_id)
            return
        self.blocked_paper.discard(job_id)
        attempt = self.journal.get(self.scope, job_id)
        token = attempt["token"] if attempt and attempt["state"] == "claiming" else str(uuid4())
        self.journal.put(self.scope, job_id, token, "claiming")
        claim = {"clientId": self.settings["clientId"], "claimToken": token}
        try:
            packet = self.client.request("POST", f"printium/jobs/{job_id}/claim-binary", claim)
        except ApiError as error:
            if error.status in (404, 409):
                self.journal.put(self.scope, job_id, token, 'acknowledged', 'Claim not available')
                return
            raise
        metadata = packet.get('job', {}) if 'document' in packet else packet
        self.emit('job_update', {**job, **metadata, 'state': 'claimed', 'localOutcome': False})
        dispatched = False
        heartbeat_stop = threading.Event()

        def heartbeat():
            try:
                while not heartbeat_stop.wait(30):
                    try:
                        self.client.request("POST", f"printium/jobs/{job_id}/heartbeat", claim)
                    except Exception as error:
                        self.emit("log", f"Print heartbeat interrupted: {error}")
            finally:
                self.client.close_thread_session()

        heartbeat_thread = threading.Thread(target=heartbeat, daemon=True)
        heartbeat_thread.start()

        def before_dispatch():
            nonlocal dispatched
            self.journal.put(self.scope, job_id, token, "dispatching")
            dispatched = True

        try:
            document = packet['document'] if 'document' in packet else self.client.download_document(job_id, job.get('bytes', 0))
            if document["requestId"] != job_id:
                raise ValueError("The document does not match this job.")
            printer = self.settings["labelPrinter" if document["kind"] == "labels" else "invoicePrinter"]
            self.emit("status", f"Submitting {job['title']} to {printer}…")
            print_document(printer, document, before_dispatch)
            state, detail = "submitted", f"Submitted to {printer}."
        except Exception as error:
            state, detail = ("review" if dispatched else "failed"), str(error)[:500]
        finally:
            heartbeat_stop.set()
            heartbeat_thread.join(20)
        self.journal.put(self.scope, job_id, token, state, detail)
        self.emit('job_update', {**job, **metadata, 'claimToken': token, 'state': state, 'detail': detail, 'localOutcome': True})
        self.acknowledge(job_id, token, state, detail)
        self.emit("log", f"{job['title']}: {detail}")

    def run_job(self, job):
        try:
            with self.dispatch_lock:
                if not self.stop.is_set() and not self.paused.is_set():
                    self.process(job)
        except Exception as error:
            self.emit('log', f"Job processing interrupted: {error}")
            if isinstance(error, ApiError) and error.status in (401, 403):
                self.stop.set()
        finally:
            self.client.close_thread_session()
            self.active_job = None
            self.wake.set()

    def run(self):
        try:
            connected = False
            while not self.stop.is_set():
                try:
                    # The queue endpoint authenticates and checks operator authority on every poll.
                    self.recover()
                    jobs = self.client.initial_jobs
                    if jobs is None: jobs = self.client.request('GET', 'printium/queue')
                    self.client.initial_jobs = None
                    if not connected:
                        connected = True
                        self.emit('connected', {})
                    if jobs != self.last_jobs:
                        self.emit("jobs", jobs); self.last_jobs = jobs
                    self.blocked_paper.intersection_update(job['id'] for job in jobs)
                    waiting = next((job for job in jobs if job['state'] == 'queued' and not paper_ready(self.settings, job)), None)
                    paper = paper_size(waiting['widthMm'], waiting['heightMm']) if waiting else None
                    if paper != self.last_paper:
                        self.emit('paper_wait' if paper else 'paper_clear', paper)
                        self.last_paper = paper
                    self.emit("status", "Submitting print job…" if self.active_job else "Paused" if self.paused.is_set() else "Connected · waiting for jobs")
                    if not self.paused.is_set() and self.active_job is None:
                        for job in jobs:
                            if self.stop.is_set() or self.paused.is_set():
                                break
                            if job["state"] not in ("queued", "claimed"): continue
                            attempt = self.journal.get(self.scope, job["id"]) if job["state"] == "claimed" else None
                            recovering_claim = (attempt and attempt["state"] == "claiming" and job["state"] == "claimed"
                                                and job["clientId"] == self.settings["clientId"])
                            if job["state"] == "queued" or recovering_claim:
                                if not paper_ready(self.settings, job):
                                    if job['id'] not in self.blocked_paper:
                                        self.blocked_paper.add(job['id'])
                                    continue
                                self.active_job = job['id']
                                self.dispatch_thread = threading.Thread(target=self.run_job, args=(job,), daemon=True)
                                self.dispatch_thread.start()
                                break
                except ApiError as error:
                    if error.status in (401, 403):
                        raise
                    self.emit("status", f"Connection interrupted · {error}")
                except Exception as error:
                    self.emit("status", f"Connection interrupted · {error}")
                self.wake.wait(POLL_INTERVAL); self.wake.clear()
        except Exception as error:
            self.emit("disconnected", str(error))
        finally:
            if self.dispatch_thread: self.dispatch_thread.join()
            self.client.close_thread_session()
            self.emit('stopped', None)
