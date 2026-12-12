"""Independent source-result review and an explicit 80% activation decision."""
import argparse
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import re

from bs4 import BeautifulSoup
import joblib
import numpy as np
import pandas as pd
from scipy.stats import binomtest

from config import MODEL_DIR, PROCESSED_DATA_DIR
from etl.nations_league import team
from models.international_research import AWARDED, build_features, prepare_archive, research_splits, verified_archive
from models.training_resources import training_threads
from models.validation import probability_metrics


def wilson(correct: int, total: int) -> list[float] | None:
    if not total:
        return None
    z = 1.959963984540054
    rate = correct/total
    center = (rate+z*z/(2*total))/(1+z*z/total)
    half = z*math.sqrt(rate*(1-rate)/total+z*z/(4*total*total))/(1+z*z/total)
    return [center-half,center+half]


def official_results(directory: Path) -> dict:
    manifest = json.loads((directory/'manifest.json').read_text(encoding='utf-8'))
    results = {}
    for source in manifest['sources']:
        raw = (directory/source['filename']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != source['sha256']:
            raise ValueError('Official source checksum mismatch')
        page = BeautifulSoup(raw,'html.parser')
        date = None
        for node in page.select('h2,h3,p'):
            for line in node.get_text('\n',strip=True).splitlines():
                line = ' '.join(line.split())
                heading = re.fullmatch(r'(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),? (\d{1,2}) ([A-Z][a-z]+)(?: 20\d{2})?',line)
                if heading:
                    date = datetime.strptime(f'{source["year"]} {heading[1]} {heading[2]}','%Y %d %B').strftime('%Y-%m-%d')
                    continue
                match = re.fullmatch(r'(?:[ABCD]\d:?\s+)?(.+?)\s+(\d+)\s*[-–]\s*(\d+)\s+(.+?)(\*)?',line)
                if not match or date is None or date[5:7] not in {'09','10','11'}:
                    continue
                key = (date,team(match[1]),team(match[4]))
                if key in AWARDED or match[5]:
                    continue
                score = (int(match[2]),int(match[3]))
                if key in results and results[key] != score:
                    raise ValueError('Conflicting official results')
                results[key] = score
    return results


def audit(run: Path, archive: Path, official: Path, output: Path) -> dict:
    serving = [MODEL_DIR/'league_models/serving.json',PROCESSED_DATA_DIR/'league_predictions.json']
    fingerprint = lambda: {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in serving if p.exists()}
    before = fingerprint()
    metrics = json.loads((run/'metrics.json').read_text(encoding='utf-8'))
    for filename,digest in metrics['artifact_hashes'].items():
        if hashlib.sha256((run/filename).read_bytes()).hexdigest() != digest:
            raise ValueError('Model artifact integrity failed')
    verified_archive(archive)
    source = prepare_archive(pd.read_csv(archive/'results.csv'),pd.read_csv(archive/'shootouts.csv'),pd.Timestamp.now(tz='UTC'))
    saved = pd.read_parquet(run/'dataset.parquet')
    core = ['date','home_team','away_team','home_score','away_score','result','neutral','competition']
    pd.testing.assert_frame_equal(source[core].reset_index(drop=True),saved[core].reset_index(drop=True),check_dtype=False)
    X,fixtures = build_features(saved)
    splits = research_splits(fixtures)
    for left,right in [('train','tune'),('tune','calibration'),('development','calibration'),('calibration','test')]:
        if fixtures.iloc[splits[left]].date.max() >= fixtures.iloc[splits[right]].date.min():
            raise ValueError('Chronological periods overlap')
    idx = splits['test']
    holdout = fixtures.iloc[idx].copy()
    labels = {name:i for i,name in enumerate(metrics['classes'])}
    truth = holdout.result.map(labels).to_numpy()
    model = joblib.load(run/'model.pkl')
    with training_threads(2):
        probabilities = model.predict_proba(X.iloc[idx])
    frozen = pd.read_csv(run/'holdout_predictions.csv')
    for column in ['date','home_team','away_team','home_score','away_score','result','neutral']:
        actual = holdout[column].reset_index(drop=True)
        expected = frozen[column]
        if column == 'date':
            expected = pd.to_datetime(expected,utc=True)
        pd.testing.assert_series_equal(actual,expected,check_names=False,check_dtype=False)
    np.testing.assert_allclose(probabilities,frozen[metrics['classes']],rtol=0,atol=1e-12)
    official_scores = official_results(official)
    missing,conflicts,matched = [],[],0
    for row in holdout.itertuples():
        key = (row.date.strftime('%Y-%m-%d'),row.home_team,row.away_team)
        if key not in official_scores:
            missing.append(key)
        elif official_scores[key] != (row.home_score,row.away_score):
            conflicts.append({'fixture':key,'dataset':[row.home_score,row.away_score],'official':official_scores[key]})
        else:
            matched += 1
    prediction = probabilities.argmax(axis=1)
    correct = prediction == truth
    confidence = probabilities.max(axis=1)
    scores = probability_metrics(truth,probabilities,metrics['classes'])
    prior_idx = splits['development'][fixtures.iloc[splits['development']].competition.eq('UNL').to_numpy()]
    counts = np.bincount(fixtures.iloc[prior_idx].result.map(labels),minlength=3)+1
    draw = counts[labels['draw']]/counts.sum()
    home = X.iloc[idx].home_expected.to_numpy()
    elo = np.column_stack([(1-draw)*(1-home),np.full(len(idx),draw),(1-draw)*home])
    baseline = elo.argmax(axis=1) == truth
    wins = int((correct & ~baseline).sum())
    losses = int((~correct & baseline).sum())
    subsets = []
    for threshold in [.5,.6,.7,.8,.9]:
        chosen = confidence >= threshold
        n = int(chosen.sum())
        k = int(correct[chosen].sum())
        subsets.append({'threshold':threshold,'predictions':n,'correct':k,'coverage':n/len(idx),
                        'accuracy':k/n if n else None,'wilson_95pct':wilson(k,n)})
    per_class = {name:{'actual':int((truth==i).sum()),'correct':int((correct & (truth==i)).sum()),
                       'predicted':int((prediction==i).sum())} for name,i in labels.items()}
    n,k = len(idx),int(correct.sum())
    passed = k/n >= .8 and matched == n and not conflicts and not missing
    report = {'status':'reviewed_against_official_results','target_accuracy':.8,
        'activation_decision':'not_activated' if not passed else 'requires_prospective_validation',
        'model_directory':str(run),'model_class':type(model).__name__,'selected':metrics['selected'],
        'artifact_hashes_verified':True,'source_dataset_rebuilt_and_equal':True,'holdout_identity_dates_scores_labels_verified':True,
        'probability_replay_verified':True,'chronology_verified':True,'source_rows':len(source),
        'official_results_parsed':len(official_scores),'official_holdout_matches':matched,
        'official_missing':missing,'official_conflicts':conflicts,
        'test':{key:scores[key] for key in ['samples','accuracy','log_loss','brier_score','confusion_matrix']},
        'correct_predictions':k,'wrong_predictions':n-k,'accuracy_wilson_95pct':wilson(k,n),
        'required_correct_for_80pct':math.ceil(.8*n),'shortfall_correct':max(0,math.ceil(.8*n)-k),
        'outcomes':per_class,'confidence_subsets_descriptive_only':subsets,
        'elo_recalculated':{key:value for key,value in probability_metrics(truth,elo,metrics['classes']).items() if key in ['accuracy','log_loss','brier_score']},
        'paired_vs_elo':{'model_only_correct':wins,'elo_only_correct':losses,
                        'exact_mcnemar_p_two_sided':float(binomtest(wins,wins+losses,.5).pvalue) if wins+losses else 1.0},
        'prospective_pre_kickoff_predictions_verified':0,'roi_verified':False,
        'reason':'Whole-holdout accuracy below 80%; weak draw recall; retrospective evaluation and historical odds timing do not establish live performance.',
        'serving_files_before':before,'serving_files_after':fingerprint(),
        'serving_unchanged':before==fingerprint(),'official_sources':json.loads((official/'manifest.json').read_text(encoding='utf-8'))['sources']}
    output.mkdir(parents=True,exist_ok=False)
    (output/'audit.json').write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    scored = frozen.copy()
    scored['predicted_result'] = [metrics['classes'][i] for i in prediction]
    scored['correct'] = correct
    scored['confidence'] = confidence
    scored.to_csv(output/'audited_predictions.csv',index=False)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['run','archive','official','output']:
        parser.add_argument('--'+name,type=Path,required=True)
    args = parser.parse_args()
    result = audit(args.run,args.archive,args.official,args.output)
    print(json.dumps({k:v for k,v in result.items() if k not in ['official_sources','serving_files_before','serving_files_after']},indent=2))
