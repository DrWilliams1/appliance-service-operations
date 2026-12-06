"""Verify the published snapshot, data lineage, and recorded evidence offline."""
from pathlib import Path
import hashlib
import json
from prepare_data import verify_data

ROOT = Path(__file__).resolve().parent


def main():
    manifest = json.loads((ROOT / 'SHA256SUMS.json').read_text())
    for name, expected in manifest.items():
        path = ROOT / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f'Published snapshot differs: {name}')
    data = verify_data(ROOT / 'data')
    tests = json.loads((ROOT / 'results/test_report.json').read_text())
    if not tests['successful'] or tests['failures'] or tests['errors'] or tests['skipped']:
        raise ValueError('Recorded test run did not fully pass')
    if tests['tests_run'] != len(tests['test_ids']):
        raise ValueError('Recorded test count differs from test identities')
    for name, expected in tests['source_sha256'].items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f'Source changed since the recorded test run: {name}')
    demo = json.loads((ROOT / 'results/demo_report.json').read_text())
    checks = demo['verification']['checks']
    if demo['verification']['failed'] or not all(c['passed'] for c in checks):
        raise ValueError('Recorded demonstration contains a failed check')
    if demo['verification']['passed'] != len(checks):
        raise ValueError('Demonstration check count is inconsistent')
    if demo['real_world_data']['sha256'] != data['models_sha256']:
        raise ValueError('Demonstration used a different catalogue')
    notebook = json.loads((ROOT / 'notebooks/Service_Operations_Walkthrough.ipynb').read_text())
    code_cells = [c for c in notebook['cells'] if c['cell_type'] == 'code']
    if any(c.get('execution_count') is None for c in code_cells):
        raise ValueError('The published notebook contains an unexecuted code cell')
    if any(o['output_type'] == 'error' for c in code_cells for o in c.get('outputs', [])):
        raise ValueError('The published notebook contains an execution error')
    print(json.dumps({'status':'passed','published_files_checked':len(manifest),
                      'real_model_records':data['model_count'],
                      'source_records_verified':data['source_records_verified'],
                      'recorded_tests_passed':tests['tests_run'],
                      'demonstration_checks_passed':len(checks),
                      'executed_notebook_cells':len(code_cells)}, indent=2))


if __name__ == '__main__':
    main()
