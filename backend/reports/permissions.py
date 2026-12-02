from customers.models import TaiKhoan
from config.decorators import role_required


def yeu_cau_quan_ly_bao_cao(ham_view):
    """
    Quy tắc M5-BR11/12: chỉ Quản lý (MANAGER) mới được xem và xuất báo cáo.
    """
    return role_required(TaiKhoan.VaiTro.MANAGER)(ham_view)
