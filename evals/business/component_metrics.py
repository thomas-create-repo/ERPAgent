"""Offline component evidence. No Docker or real model benchmark."""
import io
import json
import unittest
from pathlib import Path


def main():
    groups = {
        'sandbox_and_isolation': [
            'test_sandbox_lifecycle.SandboxProxyTests',
            'test_sandbox_lifecycle.HealthRecoveryTests',
            'test_sandbox_lifecycle.SkillsLifecycleTests',
            'test_sandbox_lifecycle.IsolationTests',
            'test_sandbox_lifecycle.MongoNamespaceTests'],
    }
    results = {}
    for label, names in groups.items():
        suite = unittest.TestLoader().loadTestsFromNames(names)
        r = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
        results[label] = dict(total=r.testsRun, failures=len(r.failures), errors=len(r.errors), skipped=len(r.skipped))
    output = {'scope': 'offline fake sandbox/store; no real Docker recovery time or concurrency measured',
              'regression': results,
              'caveat': 'Not a production reliability guarantee.'}
    target = Path(__file__).parent / 'results/component-v1.json'
    target.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == '__main__': main()
