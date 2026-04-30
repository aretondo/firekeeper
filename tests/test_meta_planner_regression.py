import unittest
from unittest.mock import patch

from tools.meta_planner import initial_plan, load_config, resume_plan
from tools.plan_store import delete_plan, save_plan
from tools.tool_registry import get_catalog


class MetaPlannerRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config()
        self.catalog = get_catalog()

    @patch("tools.meta_planner._call_llm")
    def test_talk_plan_keeps_reasoner_even_with_llm_clarification(self, mock_call_llm):
        # Simula LLM pedindo clarificação, mas com pipe canônica forte de palestra.
        mock_call_llm.return_value = (
            '{"reasoning":"x","clarifications_needed":["me diga mais"],'
            '"state":"standby","steps":[]}'
        )

        plan = initial_plan(
            goal="crie uma pequena palestra com 3 tópicos sobre a Boa Nova usando a memória",
            persona="romano",
            context={"room": "atelie"},
            catalog=self.catalog,
            cfg=self.cfg,
        )

        self.assertEqual(plan.get("state"), "running")
        self.assertEqual([s.get("tool") for s in plan.get("steps", [])], ["memory_profile", "reasoner"])
        self.assertEqual(plan.get("clarifications_needed"), [])
        self.assertEqual(plan.get("metadata", {}).get("default_pipeline_name"), "atelier_talk_from_memory")
        self.assertEqual(plan.get("metadata", {}).get("confidence"), "high")

    def test_resume_keeps_reasoner_step_with_context_placeholder(self):
        plan_id = "zz_test_resume_keep_reasoner"
        persona = "romano"
        steps = [
            {
                "step": 0,
                "title": "Mapear memória relevante para a palestra",
                "tool": "memory_profile",
                "description": "",
                "cli_args": {"persona": persona, "query": "boa nova"},
                "produces": "memory_profile",
                "depends_on": [],
                "status": "pending",
            },
            {
                "step": 1,
                "title": "Gerar palestra curta com 3 tópicos",
                "tool": "reasoner",
                "description": "",
                "cli_args": {
                    "persona": persona,
                    "question": "Com base no perfil: {memory_profile_prompt} e no pedido",
                },
                "produces": "content_draft",
                "depends_on": [0],
                "status": "pending",
            },
        ]

        save_plan(plan_id, persona, "teste", steps, state="standby")
        try:
            out = resume_plan(
                plan_id=plan_id,
                persona=persona,
                sources=[],
                context_note="sem informação adicional",
                cfg=self.cfg,
            )
            tools = [s.get("tool") for s in out.get("steps", [])]
            self.assertEqual(out.get("state"), "resuming")
            self.assertIn("reasoner", tools)
            self.assertIn("memory_profile", tools)
        finally:
            delete_plan(plan_id, persona)

    @patch("tools.meta_planner._call_llm")
    def test_low_confidence_requires_explicit_pipeline_choice(self, mock_call_llm):
        # Sem steps + clarificação -> confiança baixa e HITL obrigatório.
        mock_call_llm.return_value = (
            '{"reasoning":"incerto","clarifications_needed":["faltam dados"],'
            '"state":"standby","steps":[]}'
        )

        plan = initial_plan(
            goal="preciso de ajuda",
            persona="romano",
            context={"room": "atelie"},
            catalog=self.catalog,
            cfg=self.cfg,
        )

        self.assertEqual(plan.get("state"), "standby")
        self.assertEqual(plan.get("metadata", {}).get("confidence"), "low")
        self.assertTrue(plan.get("metadata", {}).get("pipeline_options"))
        clarifs = plan.get("clarifications_needed", [])
        self.assertTrue(any("Escolha uma opção" in q for q in clarifs))

    @patch("tools.meta_planner._call_llm")
    def test_lesson_plan_goal_builds_day_based_canonical_pipeline(self, mock_call_llm):
        mock_call_llm.return_value = (
            '{"reasoning":"x","clarifications_needed":[],"state":"running","steps":[]}'
        )

        plan = initial_plan(
            goal="quero gerar um plano de aula de 5 dias sobre a Boa Nova usando a memória",
            persona="romano",
            context={"room": "atelie"},
            catalog=self.catalog,
            cfg=self.cfg,
        )

        self.assertEqual(plan.get("state"), "running")
        self.assertEqual(plan.get("metadata", {}).get("default_pipeline_name"), "atelier_lesson_plan_from_memory")
        self.assertEqual([s.get("tool") for s in plan.get("steps", [])], ["memory_profile", "reasoner"])
        q = str(plan.get("steps", [])[1].get("cli_args", {}).get("question", ""))
        self.assertIn("5 dias", q)
        self.assertIn("atelier_lesson_plan_from_memory", plan.get("metadata", {}).get("pipeline_options", []))

    def test_resume_accepts_explicit_pipeline_choice(self):
        plan_id = "zz_test_resume_hitl_pipeline"
        persona = "romano"
        metadata = {
            "room": "atelie",
            "pipeline_options": [
                "atelier_content_generation",
                "atelier_talk_from_memory",
                "atelier_memory_overview",
            ],
        }
        save_plan(plan_id, persona, "crie uma pequena palestra com 3 tópicos", [], state="standby", metadata=metadata)
        try:
            out = resume_plan(
                plan_id=plan_id,
                persona=persona,
                sources=[],
                context_note="opção 2",
                cfg=self.cfg,
            )
            tools = [s.get("tool") for s in out.get("steps", [])]
            self.assertEqual(out.get("state"), "resuming")
            self.assertEqual(out.get("metadata", {}).get("selected_pipeline"), "atelier_talk_from_memory")
            self.assertEqual(tools, ["memory_profile", "reasoner"])
        finally:
            delete_plan(plan_id, persona)


if __name__ == "__main__":
    unittest.main()
