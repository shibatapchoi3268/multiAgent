import pytest
from core.state import AgentState
from generated_workspace.chat_tiengviet import xu_ly_tin_nhan


def test_agent_state_initialization():
    """Kiểm tra khởi tạo AgentState với các giá trị mặc định hợp lệ."""
    state: AgentState = {
        "task": "Test task",
        "plan": "",
        "code": "",
        "test_code": "",
        "test_results": "",
        "debug_logs": "",
        "review_results": "",
        "attempt": 0,
        "success": False,
    }
    assert state["task"] == "Test task"
    assert state["attempt"] == 0
    assert state["success"] is False


def test_xu_ly_tin_nhan_chao_hoi():
    """Kiểm tra hàm xu_ly_tin_nhan phản hồi đúng khi chào hỏi."""
    response = xu_ly_tin_nhan("Xin chào")
    assert "Xin chào" in response


def test_xu_ly_tin_nhan_tinh_nang():
    """Kiểm tra phản hồi khi hỏi về chức năng trợ lý."""
    response = xu_ly_tin_nhan("Bạn có thể giúp gì?")
    assert "trợ lý ảo" in response


def test_xu_ly_tin_nhan_mac_dinh():
    """Kiểm tra phản hồi mặc định cho chuỗi không xác định."""
    response = xu_ly_tin_nhan("xyzabc123456")
    assert "Tôi chưa hiểu rõ ý bạn" in response
