"""Immutable scenarios and single-worker experiments using the live delivery engine."""
import logging
from concurrent.futures import ThreadPoolExecutor
from threading import RLock

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError
from algorithms.city_delivery import CITIES
from backend.delivery_scenarios import (
    ScenarioDocument,
    example_document,
    fingerprint,
    find_order_safety_warnings,
)
from backend.delivery_evaluation import evaluate_scenario
from backend import delivery_api

router = APIRouter(prefix='/api/delivery', tags=['delivery-workbench'])
executor = None
job_lock = RLock()
logger = logging.getLogger(__name__)


class SaveScenario(BaseModel):
    scenario: dict
    request_id: str = Field(min_length=1, max_length=100)
    parent_id: str | None = None


class ExperimentRequest(BaseModel):
    scenario_id: str
    request_id: str = Field(min_length=1, max_length=100)
    include_distance_eta: bool = False
    distance_tolerance: float = Field(default=.05, ge=0, le=1, allow_inf_nan=False)


def parse_document(data):
    try:
        return ScenarioDocument.model_validate(data)
    except ValidationError as error:
        message = '；'.join('.'.join(map(str, item['loc'])) + '：' + item['msg'] for item in error.errors())
        raise HTTPException(status_code=422, detail=message) from error


def get_scenario(scenario_id):
    item = delivery_api.initialize_storage().workbench_get('scenario', scenario_id)
    if item is None:
        raise HTTPException(status_code=404, detail='场景版本不存在')
    return item


@router.get('/scenarios/example')
def example(city_id: str = 'shenzhen', seed: int = Query(42, ge=0, le=2147483647), order_count: int = Query(6, ge=0, le=200)):
    city = next((item for item in CITIES if item['id'] == city_id), None)
    if city is None:
        raise HTTPException(status_code=422, detail='请选择示例城市')
    return example_document(city['lon'], city['lat'], city['name'], seed, order_count).model_dump(mode='json')


@router.get('/scenarios')
def list_scenarios():
    return {'scenarios': delivery_api.initialize_storage().workbench_list('scenario')}


@router.get('/scenarios/{scenario_id}')
def read_scenario(scenario_id: str):
    return get_scenario(scenario_id)


@router.get('/scenarios/{scenario_id}/safety-warnings')
def read_scenario_safety_warnings(scenario_id: str):
    item = get_scenario(scenario_id)
    document = ScenarioDocument.model_validate(item['document'])
    warnings = find_order_safety_warnings(document)
    return {
        'scenario_id': item['id'],
        'safety_warnings': warnings,
    }


@router.post('/scenarios')
def save_scenario(request: SaveScenario):
    doc = parse_document(request.scenario)
    if doc.dispatch_snapshot:
        raise HTTPException(422, '调度快照仅可作为运行记录导入，不能保存为独立实验场景')
    if request.parent_id:
        get_scenario(request.parent_id)
    document = doc.model_dump(mode='json')
    content = {'document': document, 'parent_id': request.parent_id}
    record = {'format': 'saved-delivery-scenario-v1', 'name': doc.name, 'city_name': doc.city_name,
              'parent_id': request.parent_id, 'input_fingerprint': fingerprint(doc), 'document': document}
    try:
        return delivery_api.initialize_storage().workbench_create('scenario', request.request_id, content, record)[0]
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


def execute_experiment(database, item):
    try:
        database.experiment_update(item['id'], status='RUNNING')
        scenario = database.workbench_get('scenario', item['scenario_id'])
        include = item.get('include_distance_eta', False)
        tolerance = item.get('distance_tolerance', .05)
        methods = ('shortest', 'nearest', 'distance_eta') if include else ('shortest', 'nearest')
        result = {'format': 'delivery-experiment-result-v2' if include else 'delivery-experiment-result-v1', 'scenario_id': scenario['id'],
                  'input_fingerprint': scenario['input_fingerprint'], 'algorithm_version': item['algorithm_version'],
                  'document': scenario['document'],
                  'strategies': [evaluate_scenario(scenario['document'], method, tolerance) for method in methods]}
        database.experiment_update(item['id'], status='SUCCEEDED', result=result, error=None)
    except Exception as error:
        logger.exception('Delivery experiment failed: %s', item['id'])
        database.experiment_update(item['id'], status='FAILED', error=str(error))


@router.post('/experiments')
def create_experiment(request: ExperimentRequest):
    global executor
    with job_lock:
        database = delivery_api.initialize_storage()
        scenario = get_scenario(request.scenario_id)
        content = request.model_dump(exclude={'request_id'})
        if not request.include_distance_eta:
            content.pop('include_distance_eta')
            content.pop('distance_tolerance')
        record = {'format': 'delivery-experiment-v2' if request.include_distance_eta else 'delivery-experiment-v1',
                  'scenario_id': scenario['id'], 'name': scenario['name'],
                  **({'include_distance_eta': True, 'distance_tolerance': request.distance_tolerance}
                     if request.include_distance_eta else {}),
                  'input_fingerprint': scenario['input_fingerprint'],
                  'algorithm_version': 'delivery-scenario-runtime-v2' if request.include_distance_eta else 'delivery-scenario-runtime-v1',
                  'status': 'PENDING', 'error': None, 'result': None}
        try:
            item, created = database.workbench_create('experiment', request.request_id, content, record)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if created:
            if executor is None:
                executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='delivery-experiment')
            executor.submit(execute_experiment, database, item)
        return item


@router.get('/experiments')
def list_experiments():
    return {'experiments': delivery_api.initialize_storage().workbench_list('experiment')}


@router.get('/experiments/{experiment_id}')
def read_experiment(experiment_id: str):
    item = delivery_api.initialize_storage().workbench_get('experiment', experiment_id)
    if item is None:
        raise HTTPException(status_code=404, detail='实验不存在')
    return item


def shutdown_experiments():
    global executor
    with job_lock:
        if executor is not None:
            executor.shutdown(wait=True)
            executor = None
