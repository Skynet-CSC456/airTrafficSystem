"""Reliable bounded-lifecycle workers; independent connections for each subsystem."""
import threading
from contextlib import closing
from src.db import create_database, Team
from src.tower.occupancy import process_requests_with_occupancy as process_requests
from src.integration.consumers import consume
from src.radar.conflicts import process_conflict_resolutions, send_conflict_signals
from src.radar.messaging import save_request
from src.radar.separation import process_unsafe_separation
from src.tower.r2_worker import run_cycle


class Runtime:
    def __init__(self, application, interval=0.1, *, separation_r2=False):
        self.application = application
        self.interval = interval
        self.separation_r2 = separation_r2
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.status = {}
        self.threads = []
        application.runtime = self

    def health(self):
        with self.lock:
            return {key:dict(value) for key,value in self.status.items()}

    def start(self):
        roles = {'tower': self._tower_cycle,
                 'radar': self._radar_cycle,
                 'command':lambda db:consume(db,Team.COMMAND)}
        ready = []
        for role,work in roles.items():
            event = threading.Event(); ready.append(event)
            thread = threading.Thread(target=self._run,args=(role,work,event),name='skynet-'+role,daemon=True)
            self.threads.append(thread);thread.start()
        if not all(e.wait(10) for e in ready) or not all(v['healthy'] for v in self.health().values()):
            self.close()
            raise RuntimeError('Subsystem workers failed to start: '+str(self.health()))
        return self

    def _tower_cycle(self, db):
        if self.separation_r2:
            run_cycle(db, self.application.tower_factory(db))
        else:
            process_requests(db)

    def _radar_cycle(self, db):
        consume(db, Team.RADAR)
        if self.separation_r2:
            # Project Command-originated Tower outcomes for Radar conflict detection.
            for row in db.list_shared_state(category='radar_clearance'):
                decision = row['payload']
                save_request(db, decision['aircraft_id'], {
                    **decision, 'request_type': decision['operation'], 'status': decision['outcome'],
                })
            # A request Tower has not answered yet: an emergency waits for the answer.
            for row in db.list_shared_state(category='runway_intent'):
                intent = row['payload']
                if db.get_shared_state('radar_request:' + intent['request_id']) is None:
                    save_request(db, intent['aircraft_id'], {
                        **intent, 'request_type': intent['operation'], 'status': 'requested',
                    })
            process_conflict_resolutions(db)
            process_unsafe_separation(db)
            send_conflict_signals(db)

    def _run(self, role, work, ready):
        try:
            with closing(create_database(self.application.database)) as db:
                while not self.stop_event.is_set():
                    try:
                        with self.application.lock:
                            work(db)
                        with self.lock:self.status[role] = {'healthy':True,'error':None}
                    except Exception as exc:
                        with self.lock:self.status[role] = {'healthy':False,'error':str(exc)}
                    finally:ready.set()
                    self.stop_event.wait(self.interval)
        except Exception as exc:
            with self.lock:self.status[role] = {'healthy':False,'error':str(exc)}
            ready.set()

    def close(self):
        self.stop_event.set()
        for thread in self.threads:thread.join(timeout=6)
