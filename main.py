from pathlib import Path
from core.state import AgentState
from graph import build_graph

def main():
    app = build_graph()

    print("=== HỆ THỐNG MULTI-AGENT PHÁT TRIỂN & VÁ LỖI ===")
    print("1. Tạo mới mã nguồn theo yêu cầu")
    print("2. Sửa lỗi cho một tệp Python có sẵn")
    print("0. Thoát")
    choice = input("Chọn chế độ (0/1/2): ").strip()

    if choice == "0":
        print("Đã thoát.")
        return
    if choice not in ("1", "2"):
        print("Lựa chọn không hợp lệ. Hệ thống không thực thi gì.")
        return

    task_type = "create_new" if choice == "1" else "fix_bug"
    existing_code = ""

    if task_type == "fix_bug":
        file_path = input("Nhập đường dẫn tệp .py cần sửa: ").strip()
        p = Path(file_path)
        if not p.is_file():
            print("Không tìm thấy tệp. Dừng thực thi.")
            return
        existing_code = p.read_text(encoding="utf-8")

    requirement = input("Nhập mô tả yêu cầu (hoặc mô tả lỗi cần sửa): ").strip()
    if not requirement:
        print("Chưa nhập yêu cầu. Hệ thống dừng lại và không tự sinh nhiệm vụ.")
        return

    initial_state: AgentState = {
        "task_type": task_type,
        "requirement": requirement,
        "plan": "",
        "code": existing_code,
        "tests": "",
        "test_output": "",
        "passed": False,
        "fault_source": "",
        "fix_instruction": "",
        "error_history": [],
        "iteration": 0,
        "max_retries": 3,
    }

    result = app.invoke(initial_state)

    out_dir = Path("output")
    out_dir.mkdir(exist_ok=True)
    (out_dir / "solution.py").write_text(result["code"], encoding="utf-8")
    (out_dir / "test_solution.py").write_text(result["tests"], encoding="utf-8")

    print("\n================ HOÀN TẤT ================")
    print("Vượt qua kiểm thử:", result["passed"])
    print("Số vòng chạy:", result["iteration"])
    print("Đã lưu kết quả tại: output/solution.py và output/test_solution.py")

if __name__ == "__main__":
    main()