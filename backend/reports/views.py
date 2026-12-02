import copy
import csv
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from customers.models import LoaiKhachHang, NhanVien
from orders.models import PhuongThucThanhToan
from products.models import DanhMucSanPham, SanPham
from .permissions import yeu_cau_quan_ly_bao_cao
from .models import LoaiBaoCao, NhatKyXuatBaoCao
from . import services


def _rut_gon_json_an_toan(du_lieu: dict, do_dai_toi_da: int) -> str:
    """Serialize dict thành JSON theo đặc tả M5-UC08:
    1. Nếu JSON đầy đủ <= do_dai_toi_da: trả nguyên.
    2. Rút ngắn value chuỗi dài hơn 25 ký tự thành 22 ký tự + '...' rồi ghi JSON nén.
    3. Nếu vẫn vượt: chỉ giữ các value khác rỗng và cắt cứng ở do_dai_toi_da ký tự.
    Bước 3 có thể tạo JSON không hợp lệ nhưng đúng đặc tả (cắt cứng)."""
    ban_sao = copy.copy(du_lieu)
    chuoi_json = json.dumps(ban_sao, ensure_ascii=False)
    if len(chuoi_json) <= do_dai_toi_da:
        return chuoi_json
    # Bước 2: rút ngắn value dài hơn 25 ký tự -> 22 + "..."
    for khoa in list(ban_sao.keys()):
        if isinstance(ban_sao[khoa], str) and len(ban_sao[khoa]) > 25:
            ban_sao[khoa] = ban_sao[khoa][:22] + "..."
    chuoi_json = json.dumps(ban_sao, separators=(",", ":"), ensure_ascii=False)
    if len(chuoi_json) <= do_dai_toi_da:
        return chuoi_json
    # Bước 3: chỉ giữ value khác rỗng, cắt cứng 500 ký tự (theo đặc tả)
    chuoi_json = json.dumps(
        {khoa: gia_tri for khoa, gia_tri in ban_sao.items() if gia_tri},
        separators=(",", ":"),
        ensure_ascii=False,
    )[:do_dai_toi_da]
    return chuoi_json


CAC_KY_BAO_CAO = {
    "today",
    "7days",
    "this_month",
    "last_month",
    "this_quarter",
    "this_year",
    "custom",
}

CAC_TAB_BAO_CAO = {"revenue", "products", "recent", "area"}

# Từ điển ánh xạ mã tab sang tiêu đề tiếng Việt đưa vào context template.
TIEU_DE_TAB = {
    "revenue": "Chi tiết doanh thu",
    "products": "Sản phẩm bán chạy",
    "recent": "Giao dịch bán gần đây",
    "area": "Doanh thu theo khu vực",
}

# Whitelist 5 khóa sắp xếp bảng đơn hàng, ngăn người dùng truyền tên cột bất kỳ vào order_by.
CAC_TRUONG_SAP_XEP_DON = {"order_code", "completion_time", "customer_name", "customer_type", "total"}
CAC_KICH_THUOC_TRANG = {10, 20, 25, 50}
NHAN_CO_SO_DOANH_THU = {
    "tien_hang": "Doanh thu tiền hàng (không gồm phí vận chuyển)",
}

# Ô bắt đầu bằng = + - @ (hoặc tab/CR) có thể bị Excel hiểu là công thức.
# Số/phần trăm thuần (vd "-5.0%") vẫn giữ nguyên.
_BIEU_THUC_SO_THUAN = re.compile(r"^[+-]?\d+(?:[.,]\d+)?%?$")


def _an_toan_o_csv(gia_tri):
    """Chống CSV/Excel formula injection: thêm dấu ' trước ô văn bản nguy hiểm."""
    if (
        isinstance(gia_tri, str)
        and gia_tri
        and gia_tri[0] in ("=", "+", "-", "@", "\t", "\r")
        and not _BIEU_THUC_SO_THUAN.fullmatch(gia_tri)
    ):
        return "'" + gia_tri
    return gia_tri


def _ghi_dong_csv(trinh_ghi, dong):
    trinh_ghi.writerow([_an_toan_o_csv(o_du_lieu) for o_du_lieu in dong])


def _doc_sap_xep_don(request):
    sap_xep_don = request.GET.get("order_sort", "completion_time")
    if sap_xep_don not in CAC_TRUONG_SAP_XEP_DON:
        sap_xep_don = "completion_time"
    chieu_sap_xep_don = request.GET.get("order_sort_dir", "desc")
    if chieu_sap_xep_don not in {"asc", "desc"}:
        chieu_sap_xep_don = "desc"
    return sap_xep_don, chieu_sap_xep_don


def _doc_khoang_ngay_bao_cao(request, ky_mac_dinh="this_month"):
    ky_bao_cao = request.GET.get("preset") or ky_mac_dinh
    if ky_bao_cao not in CAC_KY_BAO_CAO:
        return None, "Kỳ báo cáo không hợp lệ. Hãy chọn lại khoảng thời gian."
    if ky_bao_cao != "custom":
        return services.phan_tich_khoang_ngay(ky_bao_cao), None

    tu_ngay_str = request.GET.get("start_date", "").strip()
    den_ngay_str = request.GET.get("end_date", "").strip()
    try:
        ngay_bat_dau = date.fromisoformat(tu_ngay_str)
        ngay_ket_thuc = date.fromisoformat(den_ngay_str)
    except ValueError:
        return None, "Vui lòng chọn đầy đủ ngày bắt đầu và ngày kết thúc."
    if ngay_bat_dau > ngay_ket_thuc:
        return None, "Ngày bắt đầu không được sau ngày kết thúc."
    hom_nay = timezone.localdate()
    if ngay_ket_thuc > hom_nay:
        return None, "Ngày kết thúc không được vượt quá hôm nay."
    if (ngay_ket_thuc - ngay_bat_dau).days > 366:
        return None, "Khoảng thời gian báo cáo không được vượt quá 366 ngày."
    return services.phan_tich_khoang_ngay("custom", tu_ngay_str, den_ngay_str), None


def _doc_bo_loc_bao_cao(request):
    ma_sp = request.GET.get("product", "").strip()
    ma_dm = request.GET.get("category", "").strip()
    if ma_sp and not SanPham.objects.filter(ma_sp=ma_sp).exists():
        return None, "Không tìm thấy sản phẩm trong bộ lọc báo cáo."
    if ma_dm and not DanhMucSanPham.objects.filter(ma_dm=ma_dm).exists():
        return None, "Không tìm thấy danh mục trong bộ lọc báo cáo."

    cac_moc_tien = {}
    for truong_tham_so, khoa_bo_loc in (("amount_min", "tien_tu"), ("amount_max", "tien_den")):
        gia_tri_tho = request.GET.get(truong_tham_so, "").strip()
        if not gia_tri_tho:
            cac_moc_tien[khoa_bo_loc] = None
            continue
        try:
            gia_tri = Decimal(gia_tri_tho)
        except InvalidOperation:
            return None, "Giá trị tiền phải là một số hợp lệ."
        if not gia_tri.is_finite() or gia_tri < 0:
            return None, "Giá trị tiền phải lớn hơn hoặc bằng 0."
        cac_moc_tien[khoa_bo_loc] = gia_tri

    if (
        cac_moc_tien["tien_tu"] is not None
        and cac_moc_tien["tien_den"] is not None
        and cac_moc_tien["tien_tu"] > cac_moc_tien["tien_den"]
    ):
        return None, "Mức tiền tối thiểu không được lớn hơn mức tối đa."

    return {
        "ma_sp": ma_sp or None,
        "ma_dm": ma_dm or None,
        "tien_tu": cac_moc_tien["tien_tu"],
        "tien_den": cac_moc_tien["tien_den"],
    }, None


def _phan_hoi_loi_bo_loc(request, thong_bao, *, la_api=False):
    if la_api:
        return JsonResponse({"status": "error", "message": thong_bao}, status=400)
    return render(
        request,
        "reports/filter_error.html",
        {
            "page_title": "Không thể áp dụng bộ lọc",
            "error_message": thong_bao,
        },
        status=400,
    )


@require_GET
@yeu_cau_quan_ly_bao_cao
def trang_tong_quan(request):
    """
    M5-UC01: Giao diện Dashboard tổng quan
    """
    loai_khach = request.GET.get("customer_type", "ALL")
    khoang_ngay, loi_ngay = _doc_khoang_ngay_bao_cao(request, ky_mac_dinh="this_month")
    if loi_ngay:
        return _phan_hoi_loi_bo_loc(request, loi_ngay)
    ky_bao_cao = khoang_ngay["preset"]
    bo_loc, loi_bo_loc = _doc_bo_loc_bao_cao(request)
    if loi_bo_loc:
        return _phan_hoi_loi_bo_loc(request, loi_bo_loc)

    # Lấy dữ liệu
    chi_so_kpi = services.lay_chi_so_tong_quan(khoang_ngay, loai_khach, **bo_loc)
    # Biểu đồ tự chọn độ chi tiết theo kỳ: mọi kỳ -> ngày; chỉ "Năm nay" -> tháng
    chuoi_thoi_gian = services.lay_chuoi_doanh_thu_theo_thoi_gian(
        khoang_ngay, loai_khach=loai_khach, **bo_loc
    )
    ti_le_khach = services.lay_ti_trong_loai_khach(khoang_ngay, **bo_loc)
    ds_trang_thai = services.lay_phan_bo_trang_thai_don(khoang_ngay, loai_khach, **bo_loc)
    tom_tat_trang_thai = services.lay_tom_tat_trang_thai_don(khoang_ngay, loai_khach, **bo_loc)
    sp_ban_chay = services.lay_san_pham_ban_chay(
        khoang_ngay, so_luong_top=5, sap_xep_theo="sl", loai_khach=loai_khach, **bo_loc
    )
    ds_loai_khach = LoaiKhachHang.objects.all()
    co_so = services.co_so_doanh_thu(bo_loc["ma_sp"], bo_loc["ma_dm"])

    ngu_canh = {
        "page_title": "Dashboard tổng quan",
        "date_range": khoang_ngay,
        "selected_preset": ky_bao_cao,
        "selected_customer_type": loai_khach,
        "customer_types": ds_loai_khach,
        "products": SanPham.objects.filter(trang_thai="ACTIVE").order_by("ten_sp"),
        "selected_product": bo_loc["ma_sp"],
        "amount_min_input": request.GET.get("amount_min", ""),
        "amount_max_input": request.GET.get("amount_max", ""),
        "has_product_filter": bool(bo_loc["ma_sp"]),
        "has_customer_revenue": any(ti_le_khach["values"]),
        "kpis": chi_so_kpi,
        "timeline": chuoi_thoi_gian,
        "customer_ratio": ti_le_khach,
        "status_list": ds_trang_thai,
        "status_summary": tom_tat_trang_thai,
        "top_products": sp_ban_chay,
        "revenue_basis": co_so,
        "revenue_basis_label": NHAN_CO_SO_DOANH_THU[co_so],
    }
    return render(request, "reports/dashboard.html", ngu_canh)


@require_GET
@yeu_cau_quan_ly_bao_cao
def trang_bao_cao_chi_tiet(request):
    """
    M5-UC02, M5-UC04, M5-UC05, M5-UC06: Giao diện Báo cáo chi tiết
    """
    tab_hien_tai = request.GET.get("tab", "revenue")
    if tab_hien_tai not in CAC_TAB_BAO_CAO:
        tab_hien_tai = "revenue"
    loai_khach = request.GET.get("customer_type", "ALL")
    ma_pttt = request.GET.get("pttt", "ALL")
    sap_xep_theo = request.GET.get("sort_by", "sl")
    sap_xep_don, chieu_sap_xep_don = _doc_sap_xep_don(request)
    cap_nhom = request.GET.get("level", "variant")
    if cap_nhom not in {"variant", "product"}:
        cap_nhom = "variant"
    tu_khoa = request.GET.get("q", "").strip()
    khoang_ngay, loi_ngay = _doc_khoang_ngay_bao_cao(request)
    if loi_ngay:
        return _phan_hoi_loi_bo_loc(request, loi_ngay)
    ky_bao_cao = khoang_ngay["preset"]
    bo_loc, loi_bo_loc = _doc_bo_loc_bao_cao(request)
    if loi_bo_loc:
        return _phan_hoi_loi_bo_loc(request, loi_bo_loc)
    try:
        trang = int(request.GET.get("page", 1))
        if trang < 1:
            raise ValueError
    except ValueError:
        return _phan_hoi_loi_bo_loc(request, "Số trang phải là số nguyên lớn hơn 0.")
    try:
        kich_thuoc_trang = int(request.GET.get("page_size", 10))
        if kich_thuoc_trang not in CAC_KICH_THUOC_TRANG:
            kich_thuoc_trang = 10
    except ValueError:
        kich_thuoc_trang = 10

    try:
        so_luong_top = int(request.GET.get("top_n", 5))
        if so_luong_top not in {5, 10, 20}:
            so_luong_top = 5
    except ValueError:
        so_luong_top = 5

    try:
        gioi_han_gan_day = int(request.GET.get("recent_limit", 10))
        if gioi_han_gan_day not in {10, 20, 50}:
            gioi_han_gan_day = 10
    except ValueError:
        gioi_han_gan_day = 10

    # 1. Tab Doanh thu: Timeline kết hợp & Bảng chi tiết đơn HT
    # Độ chi tiết biểu đồ tự động theo kỳ (mọi kỳ -> ngày; chỉ "Năm nay" -> tháng)
    chuoi_doanh_thu = services.lay_chuoi_doanh_thu_theo_thoi_gian(
        khoang_ngay,
        loai_khach,
        ma_pttt=ma_pttt,
        tu_khoa=tu_khoa,
        **bo_loc,
    )
    nhom_theo = chuoi_doanh_thu["group_by"]
    ti_le_khach = services.lay_ti_trong_loai_khach(
        khoang_ngay, ma_pttt=ma_pttt, tu_khoa=tu_khoa, **bo_loc
    )

    # Chỉ tính dữ liệu cho tab đang được người dùng xem để tối ưu hiệu năng
    chi_tiet_don = None
    sp_ban_chay = None
    sp_ban_gan_day = None
    bao_cao_khu_vuc = None

    if tab_hien_tai == "products":
        sp_ban_chay = services.lay_san_pham_ban_chay(
            khoang_ngay=khoang_ngay,
            so_luong_top=so_luong_top,
            sap_xep_theo=sap_xep_theo,
            cap_nhom=cap_nhom,
            loai_khach=loai_khach,
            ma_pttt=ma_pttt,
            tu_khoa=tu_khoa,
            **bo_loc,
        )
    elif tab_hien_tai == "recent":
        sp_ban_gan_day = services.lay_san_pham_ban_gan_day(
            gioi_han=gioi_han_gan_day,
            ma_dm=bo_loc["ma_dm"],
            ma_sp=bo_loc["ma_sp"],
            khoang_ngay=khoang_ngay,
            loai_khach=loai_khach,
            ma_pttt=ma_pttt,
            tien_tu=bo_loc["tien_tu"],
            tien_den=bo_loc["tien_den"],
            tu_khoa=tu_khoa,
        )
    elif tab_hien_tai == "area":
        bao_cao_khu_vuc = services.lay_doanh_thu_theo_khu_vuc(
            khoang_ngay, loai_khach, ma_pttt=ma_pttt, tu_khoa=tu_khoa, **bo_loc
        )
    else:
        tab_hien_tai = "revenue"
        chi_tiet_don = services.lay_chi_tiet_don_hang(
            khoang_ngay=khoang_ngay,
            loai_khach=loai_khach,
            ma_pttt=ma_pttt,
            tu_khoa=tu_khoa,
            trang=trang,
            kich_thuoc_trang=kich_thuoc_trang,
            ma_sp=bo_loc["ma_sp"],
            tien_tu=bo_loc["tien_tu"],
            tien_den=bo_loc["tien_den"],
            ma_dm=bo_loc["ma_dm"],
            sap_xep_theo=sap_xep_don,
            chieu_sap_xep=chieu_sap_xep_don,
        )

    # Dữ liệu cho bộ lọc
    ds_danh_muc = DanhMucSanPham.objects.filter(trang_thai="ACTIVE")
    ds_loai_khach = LoaiKhachHang.objects.all()
    ds_phuong_thuc_tt = PhuongThucThanhToan.objects.filter(dang_kich_hoat=True)
    co_so = services.co_so_doanh_thu(bo_loc["ma_sp"], bo_loc["ma_dm"])

    ngu_canh = {
        "page_title": "Báo cáo chi tiết",
        "active_tab": tab_hien_tai,
        "tab_titles": TIEU_DE_TAB,
        "active_tab_title": TIEU_DE_TAB[tab_hien_tai],
        "revenue_basis": co_so,
        "revenue_basis_label": NHAN_CO_SO_DOANH_THU[co_so],
        "date_range": khoang_ngay,
        "selected_preset": ky_bao_cao,
        "selected_customer_type": loai_khach,
        "selected_pttt": ma_pttt,
        "selected_category": bo_loc["ma_dm"],
        "selected_product": bo_loc["ma_sp"],
        "amount_min_input": request.GET.get("amount_min", ""),
        "amount_max_input": request.GET.get("amount_max", ""),
        "selected_sort": sap_xep_theo,
        "selected_top_n": so_luong_top,
        "selected_recent_limit": gioi_han_gan_day,
        "selected_order_sort": sap_xep_don,
        "selected_order_sort_dir": chieu_sap_xep_don,
        "selected_page_size": kich_thuoc_trang,
        "selected_group_by": nhom_theo,
        "selected_level": cap_nhom,
        "search_kw": tu_khoa,
        "current_page": trang,
        "categories": ds_danh_muc,
        "products": SanPham.objects.filter(trang_thai="ACTIVE").order_by("ten_sp"),
        "customer_types": ds_loai_khach,
        "payment_methods": ds_phuong_thuc_tt,
        # Dữ liệu các tab
        "rev_timeline": chuoi_doanh_thu,
        "customer_ratio": ti_le_khach,
        "has_customer_revenue": any(ti_le_khach["values"]),
        "order_details": chi_tiet_don,
        "top_products": sp_ban_chay,
        "recent_products": sp_ban_gan_day,
        "area_report": bao_cao_khu_vuc,
    }
    return render(request, "reports/bao-cao-chi-tiet.html", ngu_canh)


@require_GET
@yeu_cau_quan_ly_bao_cao
def api_du_lieu_tong_quan(request):
    """
    API JSON phục vụ cập nhật Dashboard bằng AJAX
    """
    loai_khach = request.GET.get("customer_type", "ALL")
    khoang_ngay, loi_ngay = _doc_khoang_ngay_bao_cao(request, ky_mac_dinh="this_month")
    if loi_ngay:
        return _phan_hoi_loi_bo_loc(request, loi_ngay, la_api=True)
    bo_loc, loi_bo_loc = _doc_bo_loc_bao_cao(request)
    if loi_bo_loc:
        return _phan_hoi_loi_bo_loc(request, loi_bo_loc, la_api=True)

    chi_so_kpi = services.lay_chi_so_tong_quan(khoang_ngay, loai_khach, **bo_loc)
    chuoi_thoi_gian = services.lay_chuoi_doanh_thu_theo_thoi_gian(khoang_ngay, loai_khach, **bo_loc)
    ti_le_khach = services.lay_ti_trong_loai_khach(khoang_ngay, **bo_loc)
    ds_trang_thai = services.lay_phan_bo_trang_thai_don(khoang_ngay, loai_khach, **bo_loc)
    tom_tat_trang_thai = services.lay_tom_tat_trang_thai_don(khoang_ngay, loai_khach, **bo_loc)
    # Giống hệt trang dashboard: top 5 theo số lượng
    sp_ban_chay = services.lay_san_pham_ban_chay(
        khoang_ngay, so_luong_top=5, sap_xep_theo="sl", loai_khach=loai_khach, **bo_loc
    )

    return JsonResponse({
        "status": "success",
        "kpis": chi_so_kpi,
        "timeline": chuoi_thoi_gian,
        "customer_ratio": ti_le_khach,
        "status_list": ds_trang_thai,
        "status_summary": tom_tat_trang_thai,
        "top_products": sp_ban_chay,
    })


@require_GET
@yeu_cau_quan_ly_bao_cao
def api_du_lieu_chi_tiet(request):
    """
    API JSON phục vụ cập nhật bảng và tab bằng AJAX
    """
    tab = request.GET.get("tab", "revenue")
    if tab not in CAC_TAB_BAO_CAO:
        return JsonResponse({"status": "error", "message": "Tab báo cáo không hợp lệ."}, status=400)
    loai_khach = request.GET.get("customer_type", "ALL")
    ma_pttt = request.GET.get("pttt", "ALL")
    sap_xep_theo = request.GET.get("sort_by", "sl")
    sap_xep_don, chieu_sap_xep_don = _doc_sap_xep_don(request)
    cap_nhom = request.GET.get("level", "variant")
    if cap_nhom not in {"variant", "product"}:
        cap_nhom = "variant"
    tu_khoa = request.GET.get("q", "").strip()
    khoang_ngay, loi_ngay = _doc_khoang_ngay_bao_cao(request)
    if loi_ngay:
        return _phan_hoi_loi_bo_loc(request, loi_ngay, la_api=True)
    bo_loc, loi_bo_loc = _doc_bo_loc_bao_cao(request)
    if loi_bo_loc:
        return _phan_hoi_loi_bo_loc(request, loi_bo_loc, la_api=True)
    try:
        trang = int(request.GET.get("page", 1))
        if trang < 1:
            raise ValueError
    except ValueError:
        return _phan_hoi_loi_bo_loc(
            request, "Số trang phải là số nguyên lớn hơn 0.", la_api=True
        )

    du_lieu = {}
    if tab == "revenue":
        du_lieu["timeline"] = services.lay_chuoi_doanh_thu_theo_thoi_gian(
            khoang_ngay,
            loai_khach,
            ma_pttt=ma_pttt,
            tu_khoa=tu_khoa,
            **bo_loc,
        )
        try:
            kich_thuoc_trang = int(request.GET.get("page_size", 10))
            if kich_thuoc_trang not in CAC_KICH_THUOC_TRANG:
                raise ValueError
        except ValueError:
            return _phan_hoi_loi_bo_loc(
                request, "Số dòng mỗi trang không hợp lệ.", la_api=True
            )
        du_lieu["orders"] = services.lay_chi_tiet_don_hang(
            khoang_ngay, loai_khach, ma_pttt, tu_khoa, trang,
            kich_thuoc_trang=kich_thuoc_trang,
            sap_xep_theo=sap_xep_don,
            chieu_sap_xep=chieu_sap_xep_don,
            **bo_loc
        )
    elif tab == "products":
        try:
            so_luong_top = int(request.GET.get("top_n", 50))
            if so_luong_top not in {5, 10, 20, 50}:
                so_luong_top = 50
        except ValueError:
            so_luong_top = 50
        du_lieu["products"] = services.lay_san_pham_ban_chay(
            khoang_ngay, so_luong_top=so_luong_top, sap_xep_theo=sap_xep_theo, cap_nhom=cap_nhom,
            loai_khach=loai_khach, ma_pttt=ma_pttt, tu_khoa=tu_khoa, **bo_loc
        )
    elif tab == "recent":
        try:
            gioi_han_gan_day = int(request.GET.get("recent_limit", 50))
            if gioi_han_gan_day not in {10, 20, 50}:
                gioi_han_gan_day = 50
        except ValueError:
            gioi_han_gan_day = 50
        du_lieu["recent"] = services.lay_san_pham_ban_gan_day(
            gioi_han=gioi_han_gan_day,
            ma_dm=bo_loc["ma_dm"],
            ma_sp=bo_loc["ma_sp"],
            khoang_ngay=khoang_ngay,
            loai_khach=loai_khach,
            ma_pttt=ma_pttt,
            tien_tu=bo_loc["tien_tu"],
            tien_den=bo_loc["tien_den"],
            tu_khoa=tu_khoa,
        )
    elif tab == "area":
        du_lieu["area"] = services.lay_doanh_thu_theo_khu_vuc(
            khoang_ngay, loai_khach, ma_pttt=ma_pttt, tu_khoa=tu_khoa, **bo_loc
        )

    return JsonResponse({"status": "success", "tab": tab, "data": du_lieu})


@require_GET
@yeu_cau_quan_ly_bao_cao
def xuat_bao_cao_csv(request):
    """
    M5-UC08: Xuất báo cáo CSV với UTF-8 BOM chuẩn để mở trong Microsoft Excel không bị lỗi font.
    Áp dụng đúng các bộ lọc đang chọn (kể cả ô tìm kiếm q và kiểu sắp xếp) như trên màn hình.
    """
    tab = request.GET.get("tab", "revenue")
    if tab not in CAC_TAB_BAO_CAO:
        return HttpResponse("Tab báo cáo không hợp lệ.", status=400)
    loai_khach = request.GET.get("customer_type", "ALL")
    ma_pttt = request.GET.get("pttt", "ALL")
    sap_xep_theo = request.GET.get("sort_by", "sl")
    sap_xep_don, chieu_sap_xep_don = _doc_sap_xep_don(request)
    tu_khoa = request.GET.get("q", "").strip()
    cap_nhom = request.GET.get("level", "variant")
    if cap_nhom not in {"variant", "product"}:
        cap_nhom = "variant"
    khoang_ngay, loi_ngay = _doc_khoang_ngay_bao_cao(request)
    if loi_ngay:
        return _phan_hoi_loi_bo_loc(request, loi_ngay)
    bo_loc, loi_bo_loc = _doc_bo_loc_bao_cao(request)
    if loi_bo_loc:
        return _phan_hoi_loi_bo_loc(request, loi_bo_loc)

    # Phải có hồ sơ nhân viên để ghi nhật ký -> kiểm tra trước khi dựng file
    nhan_vien = NhanVien.objects.filter(tai_khoan=request.user).first()
    if nhan_vien is None:
        return HttpResponse(
            "Tài khoản chưa có hồ sơ nhân viên để ghi nhật ký xuất báo cáo.",
            status=403,
        )

    phan_hoi = HttpResponse(content_type="text/csv; charset=utf-8")
    phan_hoi["Content-Disposition"] = f'attachment; filename="Bao_cao_Quy_Thu_{tab}.csv"'
    phan_hoi.write("\ufeff")

    trinh_ghi = csv.writer(phan_hoi)

    if tab == "revenue":
        _ghi_dong_csv(trinh_ghi, ["Mã đơn", "Thời điểm hoàn thành", "Khách hàng", "Loại khách", "PTTT", "Số lượng", "Tiền hàng", "Phí VC", "Tổng tiền"])
        du_lieu_don = services.lay_chi_tiet_don_hang(
            khoang_ngay,
            loai_khach,
            ma_pttt,
            tu_khoa,
            trang=1,
            kich_thuoc_trang=None,
            sap_xep_theo=sap_xep_don,
            chieu_sap_xep=chieu_sap_xep_don,
            **bo_loc,
        )
        for don in du_lieu_don["items"]:
            _ghi_dong_csv(trinh_ghi, [
                don["order_code"],
                don["completion_time"],
                don["customer_name"],
                don["customer_type"],
                don["payment_method"],
                don["quantity"],
                don.get("subtotal_raw", 0),
                don.get("shipping_fee_raw", 0),
                don.get("total_payment_raw", 0),
            ])
    elif tab == "products":
        _ghi_dong_csv(trinh_ghi, ["Hạng", "Mã", "Tên sản phẩm", "Danh mục", "Quy cách", "Giá bán TB", "Số đơn", "Số lượng", "Doanh thu (tiền hàng)", "Tỉ trọng %", "Thời điểm đơn gần nhất"])
        ds_san_pham = services.lay_san_pham_ban_chay(
            khoang_ngay, so_luong_top=None, sap_xep_theo=sap_xep_theo, cap_nhom=cap_nhom,
            loai_khach=loai_khach, ma_pttt=ma_pttt, tu_khoa=tu_khoa, **bo_loc
        )
        for san_pham in ds_san_pham:
            _ghi_dong_csv(trinh_ghi, [
                san_pham["rank"],
                san_pham["code"],
                san_pham["name"],
                san_pham["category"],
                san_pham["spec"],
                san_pham.get("price_raw", 0),
                san_pham.get("order_count", 0),
                san_pham["qty"],
                san_pham.get("revenue_raw", san_pham.get("revenue", 0)),
                san_pham["percentage"],
                san_pham["latest_order_time"],
            ])
    elif tab == "area":
        tieu_de_doanh_thu = "Doanh thu (tiền hàng)"
        _ghi_dong_csv(trinh_ghi, ["Tỉnh/Thành", "Số đơn hoàn thành", "Số khách", tieu_de_doanh_thu, "TB/đơn", "% Tổng", "So kỳ trước"])
        ds_khu_vuc = services.lay_doanh_thu_theo_khu_vuc(
            khoang_ngay, loai_khach, ma_pttt=ma_pttt, tu_khoa=tu_khoa, **bo_loc
        )
        for khu_vuc in ds_khu_vuc:
            _ghi_dong_csv(trinh_ghi, [
                khu_vuc["province"],
                khu_vuc["order_count"],
                khu_vuc.get("customer_count", 0),
                khu_vuc.get("revenue_raw", khu_vuc.get("revenue", 0)),
                khu_vuc.get("avg_per_order_raw", 0),
                khu_vuc["pct_total"],
                f"{khu_vuc['pct_change']}%" if khu_vuc["pct_change"] is not None else "—",
            ])
    elif tab == "recent":
        _ghi_dong_csv(trinh_ghi, ["Mã đơn", "Sản phẩm", "Quy cách", "Số lượng", "Đơn giá", "Thành tiền", "Loại khách", "Trạng thái đơn", "Thời điểm đặt"])
        ds_gan_day = services.lay_san_pham_ban_gan_day(
            gioi_han=None,
            ma_dm=bo_loc["ma_dm"],
            ma_sp=bo_loc["ma_sp"],
            khoang_ngay=khoang_ngay,
            loai_khach=loai_khach,
            ma_pttt=ma_pttt,
            tien_tu=bo_loc["tien_tu"],
            tien_den=bo_loc["tien_den"],
            tu_khoa=tu_khoa,
        )
        for dong in ds_gan_day:
            _ghi_dong_csv(trinh_ghi, [
                dong["order_code"],
                dong["product_name"],
                dong["spec"],
                dong["qty"],
                dong.get("unit_price_raw", dong.get("unit_price", 0)),
                dong.get("amount_raw", dong.get("amount", 0)),
                dong["customer_type"],
                dong["order_status"],
                dong["full_time"],
            ])

    loai_bao_cao = {
        "revenue": LoaiBaoCao.CHI_TIET_DOANH_THU,
        "products": LoaiBaoCao.SAN_PHAM_BAN_CHAY,
        "recent": LoaiBaoCao.SAN_PHAM_BAN_GAN_DAY,
        "area": LoaiBaoCao.KHU_VUC,
    }[tab]
    bo_loc_da_ap_dung = {
        khoa: gia_tri[:100] if khoa == "q" else gia_tri
        for khoa, gia_tri in request.GET.items()
        if khoa in {
            "preset",
            "start_date",
            "end_date",
            "customer_type",
            "pttt",
            "category",
            "product",
            "amount_min",
            "amount_max",
            "q",
            "sort_by",
            "level",
            "order_sort",
            "order_sort_dir",
        }
    }
    # M5-UC08: mã NKX dạng 7 chữ số theo đặc tả; dùng sequence từ DB + retry để tránh trùng mã
    so_thu_tu = NhatKyXuatBaoCao.objects.count() + 1
    ma_nhat_ky_xuat = f"NKX{so_thu_tu:07d}"
    while NhatKyXuatBaoCao.objects.filter(ma_nhat_ky_xuat=ma_nhat_ky_xuat).exists():
        so_thu_tu += 1
        ma_nhat_ky_xuat = f"NKX{so_thu_tu:07d}"

    bo_loc_sach = dict(bo_loc_da_ap_dung)
    bo_loc_json = _rut_gon_json_an_toan(bo_loc_sach, do_dai_toi_da=500)

    NhatKyXuatBaoCao.objects.create(
        ma_nhat_ky_xuat=ma_nhat_ky_xuat,
        nhan_vien=nhan_vien,
        loai_bao_cao=loai_bao_cao,
        ky_bao_cao=(
            f"{khoang_ngay['start_date']:%Y-%m-%d} - "
            f"{khoang_ngay['end_date']:%Y-%m-%d}"
        ),
        bo_loc_ap_dung=bo_loc_json or None,
        dinh_dang_file=NhatKyXuatBaoCao.DinhDang.CSV,
    )
    return phan_hoi
