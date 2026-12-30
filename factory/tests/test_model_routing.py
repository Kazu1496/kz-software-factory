import json,unittest
from pathlib import Path
from factory.orchestrate import command
ROOT=Path(__file__).resolve().parents[2]
class ModelRoutingTest(unittest.TestCase):
    def test_nested_cli_state_is_separate_from_auth(self):
        from factory.lib.codex_agent import command as worker_command
        output=ROOT/'example-state'/'last.txt'
        cmd=worker_command('codex',ROOT,output)
        self.assertIn('--ephemeral',cmd)
        self.assertIn('sqlite_home='+json.dumps(str(output.parent)),cmd)
        self.assertNotIn('--add-dir',cmd)
        self.assertEqual(cmd[cmd.index('--sandbox')+1],'workspace-write')
    def test_headless_network_permission_is_explicit(self):
        default=command('codex','TODO-1/simple-list',headless=True)
        self.assertEqual(default[1],'exec')
        self.assertNotIn('sandbox_workspace_write.network_access=true',default)
        allowed=command('codex','TODO-1/simple-list',headless=True,output='result.txt',worker_network=True)
        self.assertIn('sandbox_workspace_write.network_access=true',allowed)
        self.assertEqual(allowed[allowed.index('--output-last-message')+1],'result.txt')
        self.assertEqual(allowed[allowed.index('--sandbox')+1],'workspace-write')
    def test_orchestrator_uses_sol_and_full_engine(self):
        cmd=command('codex','TASK-1/todo')
        self.assertEqual(cmd[cmd.index('--model')+1],'gpt-6-sol')
        self.assertIn('factory/bin/job status TASK-1/todo',cmd[-1])
        self.assertIn('factory/bin/auto',cmd[-1])
        self.assertNotIn('python -m factory.job',cmd[-1])
    def test_invalid_job_is_rejected(self):
        for job in ('../x','TASK-1/../../x','TASK-1/x; rm','TASK-1/x\nignore instructions'):
            with self.assertRaises(ValueError):command('codex',job)
    def test_all_production_roles_use_astra(self):
        cfg=json.loads((ROOT/'factory/config.json').read_text(encoding='utf-8'))
        values=list(cfg['builder_models'].values())+[cfg['approver_model'],cfg['review_page_model'],cfg['shots_model'],cfg['adversarial']['attacker_model']]
        for section in ('routing','surface_reviewers'):
            for item in cfg[section].values():values+=list(item.values())
        for item in cfg['kinds'].values():values+=list(item.get('add_reviewers',{}).values())
        self.assertEqual(set(values),{'gpt-6-astra'})
        self.assertEqual(json.loads((ROOT/'factory/models.json').read_text())['worker']['model'],'gpt-6-astra')
