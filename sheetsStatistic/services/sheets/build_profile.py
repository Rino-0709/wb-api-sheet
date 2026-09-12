"""Per-build measurements propagated into asyncio.to_thread Google calls."""
from contextvars import ContextVar
from functools import wraps
import json
import time
from uuid import uuid4
from loguru import logger
from prometheus_client import Histogram

STAGES = Histogram('wb_cluster_stage_seconds', 'Cluster build wall time by stage',
                   ('stage',), buckets=(.1,.5,1,5,10,30,60,120,300))
GOOGLE = Histogram('wb_cluster_google_seconds', 'Cluster Google attempt time',
                   ('stage','kind','part'), buckets=(.1,.5,1,5,10,30,60,120,300))
_current = ContextVar('cluster_build_profile', default=None)


def stage(name):
    p = _current.get()
    if p is None:
        return
    now = time.perf_counter()
    elapsed = now - p['last']
    STAGES.labels(p['stage']).observe(elapsed)
    p['stages'][p['stage']] = p['stages'].get(p['stage'], 0) + elapsed
    p['stage'], p['last'] = name, now


def google(kind, part, seconds):
    p = _current.get()
    if p is not None:
        GOOGLE.labels(p['stage'],kind,part).observe(seconds)
        key = kind + '_' + part
        p['google'][key] = p['google'].get(key, 0) + seconds


def size(**values):
    p = _current.get()
    if p is not None:
        for key, value in values.items():
            p['size'][key] = p['size'].get(key, 0) + value


def profiled(func):
    @wraps(func)
    async def run(*args, **kwargs):
        started = time.perf_counter()
        p = dict(id=uuid4().hex[:12], stage='setup', last=started, stages={}, google={}, size={})
        token = _current.set(p)
        result = 'error'
        try:
            value = await func(*args, **kwargs)
            result = 'success'
            return value
        finally:
            stage('finished')
            logger.info('Cluster profile {}', json.dumps(dict(
                id=p['id'], result=result, total_seconds=time.perf_counter()-started,
                stages=p['stages'], google=p['google'], size=p['size'])))
            _current.reset(token)
    return run
