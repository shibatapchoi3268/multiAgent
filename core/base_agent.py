import re
from pathlib import Path
from typing import Dict, List
import yaml
from pydantic import BaseModel, Field, ValidationError
from core.llm import invoke_llm

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


class PromptSchema(BaseModel):
    """Khung bắt buộc: thiếu bất kỳ mục nào dưới đây sẽ báo lỗi ngay khi khởi tạo Agent."""
    name: str = Field(..., min_length=1)
    language: str = Field(default="Tiếng Việt")
    role: str = Field(..., min_length=5)
    goal: str = Field(..., min_length=5)
    constraints: List[str] = Field(..., min_length=1)
    output_format: str = Field(..., min_length=5)
    task_prompts: Dict[str, str] = Field(
        ..., description="Hướng dẫn riêng theo từng nhiệm vụ (vd: create_new, fix_bug)"
    )


class BaseAgent:
    def __init__(self, agent_key: str, required_tasks: List[str] | None = None):
        prompt_path = PROMPTS_DIR / f"{agent_key}.yaml"
        if not prompt_path.exists():
            raise FileNotFoundError(f"Thiếu tệp cấu hình prompt cho Agent: {prompt_path}")

        with open(prompt_path, "r", encoding="utf-8") as f:
            raw_data = yaml.safe_load(f)

        try:
            self.config = PromptSchema(**raw_data)
        except ValidationError as e:
            raise ValueError(f"Tệp {agent_key}.yaml thiếu mục Prompt bắt buộc:\n{e}") from e

        if required_tasks:
            missing = [t for t in required_tasks if t not in self.config.task_prompts]
            if missing:
                raise ValueError(f"Agent '{agent_key}' thiếu task_prompts cho nhiệm vụ: {missing}")

    def build_system_prompt(self, task_type: str) -> str:
        if task_type not in self.config.task_prompts:
            raise KeyError(f"Agent '{self.config.name}' chưa có hướng dẫn cho nhiệm vụ '{task_type}'")

        rules = "\n".join(f"- {rule}" for rule in self.config.constraints)
        return (
            f"VAI TRÒ: {self.config.role}\n"
            f"MỤC TIÊU: {self.config.goal}\n\n"
            f"NHIỆM VỤ CỤ THỂ ({task_type}):\n{self.config.task_prompts[task_type]}\n\n"
            f"RÀNG BUỘC BẮT BUỘC:\n{rules}\n\n"
            f"ĐỊNH DẠNG ĐẦU RA:\n{self.config.output_format}\n\n"
            f"QUY TẮC NGÔN NGỮ TUYỆT ĐỐI:\n"
            f"- Toàn bộ tiêu đề, giải thích, nhận xét và hướng dẫn PHẢI viết bằng {self.config.language} tự nhiên, rõ ràng.\n"
            f"- Không sử dụng tiêu đề hay câu giải thích bằng tiếng Anh (trừ từ khóa lập trình, tên hàm, tên biến và tên lỗi Python gốc như KeyError, SyntaxError).\n"
            f"- Giữ nguyên tên hàm, tên biến và cấu trúc mã nguồn gốc của người dùng; không tự dịch tên hàm/biến sang tiếng Việt."
        )

    def ask(self, task_type: str, user_content: str) -> str:
        system_prompt = self.build_system_prompt(task_type)
        return invoke_llm(system_prompt, user_content)

    @staticmethod
    def extract_code(text: str) -> str:
        match = re.search(r"```(?:python)?\s*(.*?)\s*```", text, re.DOTALL)
        return match.group(1).strip() if match else text.strip()