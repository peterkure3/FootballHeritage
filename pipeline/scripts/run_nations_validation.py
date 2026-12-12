"""Initialize, record, settle or inspect the frozen Nations League accuracy trial."""
import argparse
import json
from pathlib import Path

from models.nations_trial import initialize, record, settle, summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['init','cycle','summary'])
    parser.add_argument('--trial-dir',type=Path,required=True)
    parser.add_argument('--run-dir',type=Path)
    parser.add_argument('--capture',type=Path)
    parser.add_argument('--output',type=Path,help='Write a new immutable UTF-8 status snapshot')
    args = parser.parse_args()
    if args.action=='init':
        if args.run_dir is None:
            parser.error('--run-dir is required for init')
        initialize(args.run_dir,args.trial_dir)
        result = summary(args.trial_dir)
    elif args.action=='cycle':
        if args.capture is None:
            parser.error('--capture is required for cycle')
        batch = record(args.trial_dir,args.capture)
        receipt = settle(args.trial_dir,args.capture)
        result = summary(args.trial_dir) | {'recording':batch,'settlement':receipt}
    else:
        result = summary(args.trial_dir)
    content = json.dumps(result,indent=2,allow_nan=False)
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        with args.output.open('x',encoding='utf-8') as stream:
            stream.write(content)
    print(content)


if __name__ == '__main__':
    main()
