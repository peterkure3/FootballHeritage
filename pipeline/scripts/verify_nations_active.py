"""Verify active UNL forecasts over HTTP against the local pipeline database."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

import requests
from sqlalchemy import text

from api.db import get_db_connection
from models.nations_serving import registered, SNAPSHOT


def verify(base_url: str) -> dict:
    entry,_,metrics = registered()
    response = requests.get(base_url.rstrip('/')+'/api/v1/prediction-dashboard/fixtures',
        params={'competition':'UEFA Nations League','page_size':50},
        headers={'x-internal-token':os.getenv('PIPELINE_INTERNAL_TOKEN','')},timeout=30)
    response.raise_for_status()
    data = response.json()
    snapshot = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
    expected = {r['match_id']:r for r in snapshot['predictions']
                if datetime.fromisoformat(r['kickoff'])>datetime.now(timezone.utc)}
    observed = {r['match_id']:r for r in data['items']}
    if not expected or not set(expected)<=set(observed):
        raise ValueError('Expected active upcoming forecasts are missing from HTTP response')
    for identifier,candidate in expected.items():
        actual = observed[identifier]['prediction']
        if not actual or not actual['active'] or actual['status']!='current' or actual['activation_id']!=entry['activation_id']:
            raise ValueError('HTTP route did not serve the registered active Nations League model')
        if actual['probabilities']!=candidate['probabilities']:
            raise ValueError('HTTP probabilities differ from the active snapshot')
    with get_db_connection().connect() as connection:
        counts = dict(connection.execute(text("""SELECT COUNT(*) AS fixtures,
            COUNT(*) FILTER (WHERE status='FINISHED' AND result IS NOT NULL) AS completed,
            COUNT(*) FILTER (WHERE status='LIVE' AND result IS NOT NULL) AS incorrectly_settled_live
            FROM matches WHERE competition=:competition"""),{'competition':'UEFA Nations League'}).mappings().one())
    if counts['incorrectly_settled_live']:
        raise ValueError('Live fixtures were incorrectly settled')
    return {'verified_at':datetime.now(timezone.utc).isoformat(),'http_status':response.status_code,
        'active':True,'model_version':entry['model_version'],'active_http_forecasts':len(expected),
        'all_probabilities_match_snapshot':True,'database':counts,
        'measured_retrospective_accuracy':metrics['test']['accuracy'],'target_verified':False}


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url',default='http://127.0.0.1:5555')
    parser.add_argument('--output',type=Path)
    args = parser.parse_args()
    result = verify(args.base_url)
    content = json.dumps(result,indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        with args.output.open('x',encoding='utf-8') as stream:
            stream.write(content)
    print(content)
