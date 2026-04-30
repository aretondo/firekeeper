import unittest

from tools.executor import execute_meta_plan, load_config
from tools.plan_store import delete_plan, save_plan


class ExecutorRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config()

    def test_blocks_atelier_talk_without_final_reasoner(self):
        plan_id = "zz_test_exec_guard_reasoner_final"
        persona = "romano"
        steps = [
            {
                "step": 0,
                "title": "Mapear memória",
                "tool": "memory_profile",
                "description": "",
                "cli_args": {"persona": persona, "query": "boa nova"},
                "produces": "memory_profile",
                "depends_on": [],
                "status": "done",
            }
        ]
        metadata = {"room": "atelie", "default_pipeline_name": "atelier_talk_from_memory"}

        save_plan(plan_id, persona, "palestra com 3 tópicos", steps, state="running", metadata=metadata)
        try:
            out = execute_meta_plan(plan_id, persona, self.cfg, dry_run=True)
            self.assertEqual(out.get("status"), "standby")
            self.assertIn("reasoner", out.get("question", ""))
        finally:
            delete_plan(plan_id, persona)


if __name__ == "__main__":
    unittest.main()
