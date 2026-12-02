from datetime import datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from django.db import models
from django.db.models import Count, Exists, OuterRef, Sum, Q, Value
from django.db.models.functions import (
    Coalesce,
    TruncDate,
    TruncHour,
    TruncMonth,
    TruncQuarter,
    TruncWeek,
)
from django.utils import timezone

from customers.models import KhachHang
from orders.models import ChiTietDonHang, DonHang, GioHang, TrangThaiDonHang

# Chỉ nhận diện khách sỉ theo MÃ loại khách hàng, không đoán theo tên.
MA_KHACH_SI_MAC_DINH = "LKH002"


@lru_cache(maxsize=1)
def lay_ma_khach_si():
    """Lấy mã loại KH sỉ từ DB (ten_loai_kh='Khách sỉ'). Fallback về LKH002 nếu không tìm thấy."""
    from customers.models import LoaiKhachHang
    ma_khach_si = LoaiKhachHang.objects.filter(ten_loai_kh="Khách sỉ").values_list("ma_loai_kh", flat=True).first()
    return ma_khach_si or MA_KHACH_SI_MAC_DINH


CAC_MUC_NHOM_THOI_GIAN = ("hour", "day", "week", "month", "quarter")
NHAN_NHOM_THOI_GIAN = {
    "hour": "Giờ",
    "day": "Ngày",
    "week": "Tuần",
    "month": "Tháng",
    "quarter": "Quý",
}

# Quy tắc độ chi tiết của biểu đồ:
# - Hôm nay: theo giờ (24 giờ: 0h đến 23h)
# - Năm nay: theo tháng (12 tháng: Tháng 1 đến Tháng 12)
# - Các kỳ khác: theo ngày
_NHOM_THOI_GIAN_THEO_KY = {
    "today": "hour",
    "7days": "day",
    "this_month": "day",
    "last_month": "day",
    "this_quarter": "day",
    "this_year": "month",
}


def la_khach_si(ma_loai_kh):
    """Khách sỉ khi và chỉ khi mã loại khách hàng khớp mã sỉ trong DB."""
    return (ma_loai_kh or "") == lay_ma_khach_si()


def co_so_doanh_thu(ma_sp=None, ma_dm=None):
    """
    Cơ sở tính doanh thu (Cách A): luôn là tiền hàng (tong_tien_hang).
    Phí vận chuyển chỉ là tiền thu hộ cho đơn vị vận chuyển và hiện ở cột riêng.
    """
    return "tien_hang"


def _bo_loc_tim_kiem(tu_khoa):
    """Một bộ điều kiện tìm kiếm duy nhất cho mọi biểu đồ/bảng/tab/xuất CSV."""
    return (
        Q(ma_dh__icontains=tu_khoa)
        | Q(khach_hang__ma_kh__icontains=tu_khoa)
        | Q(khach_hang__ho_ten__icontains=tu_khoa)
        | Q(khach_hang__so_dien_thoai__icontains=tu_khoa)
        | Q(ho_ten_nguoi_nhan__icontains=tu_khoa)
        | Q(sdt_nguoi_nhan__icontains=tu_khoa)
    )


def _loc_don_hang(
    tap_don,
    ma_sp=None,
    tien_tu=None,
    tien_den=None,
    ma_dm=None,
    ma_pttt=None,
    tu_khoa=None,
):
    if ma_sp or ma_dm:
        dong_khop = ChiTietDonHang.objects.filter(don_hang_id=OuterRef("pk"))
        if ma_sp:
            dong_khop = dong_khop.filter(bien_the__san_pham_id=ma_sp)
        if ma_dm:
            dong_khop = dong_khop.filter(
                bien_the__san_pham__danh_muc_id=ma_dm
            )
        tap_don = tap_don.filter(Exists(dong_khop))
    if tien_tu is not None:
        tap_don = tap_don.filter(tong_tien_hang__gte=tien_tu)
    if tien_den is not None:
        tap_don = tap_don.filter(tong_tien_hang__lte=tien_den)
    if ma_pttt and ma_pttt != "ALL":
        tap_don = tap_don.filter(phuong_thuc_thanh_toan_id=ma_pttt)
    chuoi_tim_kiem = (tu_khoa or "").strip()
    if chuoi_tim_kiem:
        tap_don = tap_don.filter(_bo_loc_tim_kiem(chuoi_tim_kiem))
    return tap_don


def xac_dinh_nhom_thoi_gian(khoang_ngay, muc_yeu_cau=None):
    """
    Chọn độ chi tiết của biểu đồ theo kỳ báo cáo:
    Mọi kỳ (hôm nay, 7 ngày, tháng, quý, tuỳ chọn) -> theo ngày; chỉ "Năm nay" -> theo tháng.
    """
    if muc_yeu_cau in CAC_MUC_NHOM_THOI_GIAN:
        return muc_yeu_cau
    theo_ky = _NHOM_THOI_GIAN_THEO_KY.get(khoang_ngay.get("preset"))
    if theo_ky:
        return theo_ky
    return "day"


def _cong_thang(ngay, so_thang):
    chi_so = ngay.year * 12 + (ngay.month - 1) + so_thang
    return ngay.replace(year=chi_so // 12, month=chi_so % 12 + 1, day=1)


def _duyet_cac_ky(ngay_bat_dau, ngay_ket_thuc, nhom_theo):
    """Sinh (ngày/giờ đầu kỳ, nhãn) liên tục từ ngay_bat_dau đến ngay_ket_thuc, lấp kỳ không có dữ liệu."""
    if nhom_theo == "hour":
        for gio in range(24):
            yield gio, f"{gio}h"
    elif nhom_theo == "day":
        ngay_hien_tai = ngay_bat_dau
        while ngay_hien_tai <= ngay_ket_thuc:
            yield ngay_hien_tai, ngay_hien_tai.strftime("%d/%m")
            ngay_hien_tai += timedelta(days=1)
    elif nhom_theo == "week":
        # Tuần bắt đầu từ Thứ Hai, nhãn theo chuẩn ISO (T01...T53, không có T00)
        ngay_hien_tai = ngay_bat_dau - timedelta(days=ngay_bat_dau.weekday())
        while ngay_hien_tai <= ngay_ket_thuc:
            nam_iso, tuan_iso, _ = ngay_hien_tai.isocalendar()
            yield ngay_hien_tai, f"T{tuan_iso:02d}/{nam_iso}"
            ngay_hien_tai += timedelta(days=7)
    elif nhom_theo == "month":
        # Nhãn "Tháng 1", "Tháng 2"...; chỉ kèm năm khi kỳ báo cáo vắt qua 2 năm
        # (vd "Tháng 12/2025", "Tháng 1/2026") để không bị nhầm.
        kem_nam = ngay_bat_dau.year != ngay_ket_thuc.year
        ngay_hien_tai = ngay_bat_dau.replace(day=1)
        while ngay_hien_tai <= ngay_ket_thuc:
            nhan = (
                f"Tháng {ngay_hien_tai.month}/{ngay_hien_tai.year}"
                if kem_nam
                else f"Tháng {ngay_hien_tai.month}"
            )
            yield ngay_hien_tai, nhan
            ngay_hien_tai = _cong_thang(ngay_hien_tai, 1)
    else:  # quarter
        ngay_hien_tai = _cong_thang(
            ngay_bat_dau.replace(day=1), -((ngay_bat_dau.month - 1) % 3)
        )
        while ngay_hien_tai <= ngay_ket_thuc:
            yield ngay_hien_tai, f"Q{(ngay_hien_tai.month - 1) // 3 + 1}/{ngay_hien_tai.year}"
            ngay_hien_tai = _cong_thang(ngay_hien_tai, 3)


def _chuyen_sang_ngay(gia_tri):
    return gia_tri.date() if hasattr(gia_tri, "date") else gia_tri


def _khoa_ky(gia_tri, nhom_theo):
    if nhom_theo == "hour":
        if hasattr(gia_tri, "hour"):
            if timezone.is_aware(gia_tri):
                return timezone.localtime(gia_tri).hour
            return gia_tri.hour
        if isinstance(gia_tri, str):
            try:
                thoi_diem = datetime.fromisoformat(gia_tri)
                if timezone.is_aware(thoi_diem):
                    return timezone.localtime(thoi_diem).hour
                return thoi_diem.hour
            except Exception:
                pass
        return gia_tri
    return _chuyen_sang_ngay(gia_tri)


def _nhan_trang_thai_don(don_hang):
    ham_hien_thi = getattr(don_hang, "get_trang_thai_display", None)
    return ham_hien_thi() if callable(ham_hien_thi) else str(don_hang.trang_thai)


def phan_tich_khoang_ngay(ky_bao_cao=None, tu_ngay_str=None, den_ngay_str=None):
    """
    Quy tắc M5-BR09:
    - start_date <= end_date
    - Khoảng cách tối đa 366 ngày
    - Không vượt quá ngày hiện tại
    - Mặc định: 'this_month' (Tháng này)
    - Trả về dict chứa mốc ngày/giờ kỳ hiện tại và kỳ liền trước cùng tên kỳ đã dùng
    """
    hien_tai = timezone.now()
    hom_nay = timezone.localdate(hien_tai)

    if ky_bao_cao == "today":
        ngay_bat_dau = hom_nay
        ngay_ket_thuc = hom_nay
    elif ky_bao_cao == "7days":
        ngay_bat_dau = hom_nay - timedelta(days=6)
        ngay_ket_thuc = hom_nay
    elif ky_bao_cao == "last_month":
        # Ngày đầu tháng trước đến ngày cuối tháng trước
        ngay_dau_thang_nay = hom_nay.replace(day=1)
        ngay_cuoi_thang_truoc = ngay_dau_thang_nay - timedelta(days=1)
        ngay_dau_thang_truoc = ngay_cuoi_thang_truoc.replace(day=1)
        ngay_bat_dau = ngay_dau_thang_truoc
        ngay_ket_thuc = ngay_cuoi_thang_truoc
    elif ky_bao_cao == "this_quarter":
        quy = (hom_nay.month - 1) // 3 + 1
        thang_dau_quy = 3 * (quy - 1) + 1
        ngay_bat_dau = hom_nay.replace(month=thang_dau_quy, day=1)
        ngay_ket_thuc = hom_nay
    elif ky_bao_cao == "this_year":
        ngay_bat_dau = hom_nay.replace(month=1, day=1)
        ngay_ket_thuc = hom_nay
    elif ky_bao_cao == "custom" and tu_ngay_str and den_ngay_str:
        try:
            ngay_bat_dau = datetime.strptime(tu_ngay_str, "%Y-%m-%d").date()
            ngay_ket_thuc = datetime.strptime(den_ngay_str, "%Y-%m-%d").date()
        except ValueError:
            ngay_bat_dau = hom_nay.replace(day=1)
            ngay_ket_thuc = hom_nay
            ky_bao_cao = "this_month"
    else:
        # Mặc định: this_month
        ngay_bat_dau = hom_nay.replace(day=1)
        ngay_ket_thuc = hom_nay
        ky_bao_cao = "this_month"

    # Kiểm tra hợp lệ khoảng ngày
    if ngay_ket_thuc > hom_nay:
        ngay_ket_thuc = hom_nay
    if ngay_bat_dau > ngay_ket_thuc:
        ngay_bat_dau = ngay_ket_thuc
    if (ngay_ket_thuc - ngay_bat_dau).days > 366:
        ngay_bat_dau = ngay_ket_thuc - timedelta(days=366)

    # Chuyển sang datetime timezone-aware
    bat_dau_dt = timezone.make_aware(datetime.combine(ngay_bat_dau, time.min))
    ket_thuc_dt = timezone.make_aware(datetime.combine(ngay_ket_thuc, time.max))

    # Tính kỳ liền trước có cùng độ dài (M5-BR04, M5-BR01...)
    do_dai_ky = ngay_ket_thuc - ngay_bat_dau + timedelta(days=1)
    ky_truoc_ket_thuc = ngay_bat_dau - timedelta(days=1)
    ky_truoc_bat_dau = ky_truoc_ket_thuc - do_dai_ky + timedelta(days=1)

    ky_truoc_bat_dau_dt = timezone.make_aware(datetime.combine(ky_truoc_bat_dau, time.min))
    ky_truoc_ket_thuc_dt = timezone.make_aware(datetime.combine(ky_truoc_ket_thuc, time.max))

    return {
        "start_date": ngay_bat_dau,
        "end_date": ngay_ket_thuc,
        "start_dt": bat_dau_dt,
        "end_dt": ket_thuc_dt,
        "prev_start_dt": ky_truoc_bat_dau_dt,
        "prev_end_dt": ky_truoc_ket_thuc_dt,
        "preset": ky_bao_cao,
    }


def tinh_phan_tram_thay_doi(gia_tri_hien_tai, gia_tri_ky_truoc):
    """Tính % tăng trưởng so với kỳ trước"""
    if not gia_tri_ky_truoc:
        return None
    hien_tai = float(gia_tri_hien_tai or 0)
    ky_truoc = float(gia_tri_ky_truoc or 0)
    return round(((hien_tai - ky_truoc) / ky_truoc) * 100, 1)


def lay_chi_so_tong_quan(
    khoang_ngay,
    loai_khach=None,
    ma_sp=None,
    tien_tu=None,
    tien_den=None,
    ma_dm=None,
):
    """
    Quy tắc M5-BR01, M5-BR02, M5-BR04, M5-BR05:
    1. Doanh thu thuần: Đơn HOAN_THANH theo thoi_diem_hoan_thanh
    2. Đơn hàng: Đơn đặt theo ngay_dat, không tính DA_HUY
    3. Khách hàng mới: KhachHang.ngay_tao trong kỳ
    4. Tỉ lệ chuyển đổi: Số khách đặt đơn / Số khách tương tác (có giỏ hàng cập nhật hoặc đặt đơn)
    5. Giá trị TB/đơn: Doanh thu thuần / Số đơn hoàn thành
    6. Đơn đang xử lý: 5 trạng thái (DA_XAC_NHAN, DANG_CHUAN_BI, CHO_BO_SUNG, SAN_SANG_GIAO, DANG_GIAO)
    """
    bat_dau_dt = khoang_ngay["start_dt"]
    ket_thuc_dt = khoang_ngay["end_dt"]
    ky_truoc_bat_dau_dt = khoang_ngay["prev_start_dt"]
    ky_truoc_ket_thuc_dt = khoang_ngay["prev_end_dt"]

    # Bộ lọc cơ bản
    tap_don = _loc_don_hang(
        DonHang.objects.all(), ma_sp, tien_tu, tien_den, ma_dm
    )
    if loai_khach and loai_khach != "ALL":
        tap_don = tap_don.filter(loai_khach_hang_ap_dung_id=loai_khach)

    # 1. Doanh thu thuần (M5-BR01)
    don_ht_hien_tai = tap_don.filter(
        trang_thai=TrangThaiDonHang.HOAN_THANH,
        thoi_diem_hoan_thanh__range=(bat_dau_dt, ket_thuc_dt),
    )
    don_ht_ky_truoc = tap_don.filter(
        trang_thai=TrangThaiDonHang.HOAN_THANH,
        thoi_diem_hoan_thanh__range=(ky_truoc_bat_dau_dt, ky_truoc_ket_thuc_dt),
    )
    if ma_sp or ma_dm:
        dong_hien_tai = ChiTietDonHang.objects.filter(
            don_hang__in=don_ht_hien_tai,
        )
        dong_ky_truoc = ChiTietDonHang.objects.filter(
            don_hang__in=don_ht_ky_truoc,
        )
        if ma_sp:
            dong_hien_tai = dong_hien_tai.filter(bien_the__san_pham_id=ma_sp)
            dong_ky_truoc = dong_ky_truoc.filter(bien_the__san_pham_id=ma_sp)
        if ma_dm:
            dong_hien_tai = dong_hien_tai.filter(
                bien_the__san_pham__danh_muc_id=ma_dm
            )
            dong_ky_truoc = dong_ky_truoc.filter(
                bien_the__san_pham__danh_muc_id=ma_dm
            )
        doanh_thu_hien_tai = dong_hien_tai.aggregate(
            tong=Coalesce(Sum("thanh_tien"), Value(Decimal(0)))
        )["tong"]
        doanh_thu_ky_truoc = dong_ky_truoc.aggregate(
            tong=Coalesce(Sum("thanh_tien"), Value(Decimal(0)))
        )["tong"]
    else:
        doanh_thu_hien_tai = don_ht_hien_tai.aggregate(
            tong=Coalesce(Sum("tong_tien_hang"), Value(Decimal(0)))
        )["tong"]
        doanh_thu_ky_truoc = don_ht_ky_truoc.aggregate(
            tong=Coalesce(Sum("tong_tien_hang"), Value(Decimal(0)))
        )["tong"]

    # 2. Số đơn hàng đặt (M5-BR02)
    so_don_hien_tai = tap_don.filter(
        ngay_dat__range=(bat_dau_dt, ket_thuc_dt),
    ).exclude(trang_thai=TrangThaiDonHang.DA_HUY).count()

    so_don_ky_truoc = tap_don.filter(
        ngay_dat__range=(ky_truoc_bat_dau_dt, ky_truoc_ket_thuc_dt),
    ).exclude(trang_thai=TrangThaiDonHang.DA_HUY).count()

    # 3. Khách hàng mới (M5-BR04)
    tap_khach_moi_hien_tai = KhachHang.objects.filter(ngay_tao__range=(bat_dau_dt, ket_thuc_dt))
    tap_khach_moi_ky_truoc = KhachHang.objects.filter(ngay_tao__range=(ky_truoc_bat_dau_dt, ky_truoc_ket_thuc_dt))
    if loai_khach and loai_khach != "ALL":
        tap_khach_moi_hien_tai = tap_khach_moi_hien_tai.filter(loai_khach_hang_id=loai_khach)
        tap_khach_moi_ky_truoc = tap_khach_moi_ky_truoc.filter(loai_khach_hang_id=loai_khach)
    khach_moi_hien_tai = tap_khach_moi_hien_tai.count()
    khach_moi_ky_truoc = tap_khach_moi_ky_truoc.count()

    # 4. Tỉ lệ chuyển đổi (M5-BR05)
    # Khách có đặt đơn hợp lệ trong kỳ (loại trừ đơn hủy)
    khach_dat_don_hien_tai = (
        tap_don.filter(ngay_dat__range=(bat_dau_dt, ket_thuc_dt))
        .exclude(trang_thai=TrangThaiDonHang.DA_HUY)
        .exclude(khach_hang_id__isnull=True)
        .values("khach_hang_id")
    )

    # Khách tương tác trong kỳ: có giỏ hàng cập nhật hoặc có đặt đơn
    gio_hang_hoat_dong = GioHang.objects.filter(ngay_cap_nhat__range=(bat_dau_dt, ket_thuc_dt))
    if loai_khach and loai_khach != "ALL":
        gio_hang_hoat_dong = gio_hang_hoat_dong.filter(khach_hang__loai_khach_hang_id=loai_khach)
    if ma_sp:
        gio_hang_hoat_dong = gio_hang_hoat_dong.filter(chi_tiet__bien_the__san_pham_id=ma_sp)
    if ma_dm:
        gio_hang_hoat_dong = gio_hang_hoat_dong.filter(chi_tiet__bien_the__san_pham__danh_muc_id=ma_dm)
    khach_gio_hang_hien_tai = gio_hang_hoat_dong.exclude(khach_hang_id__isnull=True).values("khach_hang_id")

    # UNION trên DB, không kéo về Python
    khach_tuong_tac_hien_tai = khach_dat_don_hien_tai.union(khach_gio_hang_hien_tai)
    tong_khach_tuong_tac = khach_tuong_tac_hien_tai.count()
    so_khach_dat_don_hien_tai = khach_dat_don_hien_tai.count()
    ti_le_chuyen_doi_hien_tai = (
        round(so_khach_dat_don_hien_tai / tong_khach_tuong_tac * 100, 1)
        if tong_khach_tuong_tac > 0
        else None
    )

    # Kỳ trước
    khach_dat_don_ky_truoc = (
        tap_don.filter(ngay_dat__range=(ky_truoc_bat_dau_dt, ky_truoc_ket_thuc_dt))
        .exclude(trang_thai=TrangThaiDonHang.DA_HUY)
        .exclude(khach_hang_id__isnull=True)
        .values("khach_hang_id")
    )
    gio_hang_ky_truoc = GioHang.objects.filter(ngay_cap_nhat__range=(ky_truoc_bat_dau_dt, ky_truoc_ket_thuc_dt))
    if loai_khach and loai_khach != "ALL":
        gio_hang_ky_truoc = gio_hang_ky_truoc.filter(khach_hang__loai_khach_hang_id=loai_khach)
    if ma_sp:
        gio_hang_ky_truoc = gio_hang_ky_truoc.filter(chi_tiet__bien_the__san_pham_id=ma_sp)
    if ma_dm:
        gio_hang_ky_truoc = gio_hang_ky_truoc.filter(chi_tiet__bien_the__san_pham__danh_muc_id=ma_dm)
    gio_hang_ky_truoc = gio_hang_ky_truoc.exclude(khach_hang_id__isnull=True).values("khach_hang_id")

    # UNION trên DB, không kéo về Python
    khach_tuong_tac_ky_truoc = khach_dat_don_ky_truoc.union(gio_hang_ky_truoc)
    tong_tuong_tac_ky_truoc = khach_tuong_tac_ky_truoc.count()
    so_khach_dat_don_ky_truoc = khach_dat_don_ky_truoc.count()
    ti_le_chuyen_doi_ky_truoc = (
        round(so_khach_dat_don_ky_truoc / tong_tuong_tac_ky_truoc * 100, 1)
        if tong_tuong_tac_ky_truoc > 0
        else None
    )

    # 5. Giá trị trung bình / đơn
    so_don_ht_hien_tai = tap_don.filter(
        trang_thai=TrangThaiDonHang.HOAN_THANH,
        thoi_diem_hoan_thanh__range=(bat_dau_dt, ket_thuc_dt),
    ).count()
    so_don_ht_ky_truoc = tap_don.filter(
        trang_thai=TrangThaiDonHang.HOAN_THANH,
        thoi_diem_hoan_thanh__range=(ky_truoc_bat_dau_dt, ky_truoc_ket_thuc_dt),
    ).count()

    gia_tri_tb_hien_tai = round(doanh_thu_hien_tai / so_don_ht_hien_tai) if so_don_ht_hien_tai > 0 else 0
    gia_tri_tb_ky_truoc = round(doanh_thu_ky_truoc / so_don_ht_ky_truoc) if so_don_ht_ky_truoc > 0 else 0

    # 6. Đơn đang xử lý (5 trạng thái vận hành trong kỳ)
    TRANG_THAI_DANG_XU_LY = [
        TrangThaiDonHang.DA_XAC_NHAN,
        TrangThaiDonHang.DANG_CHUAN_BI,
        TrangThaiDonHang.CHO_BO_SUNG,
        TrangThaiDonHang.SAN_SANG_GIAO,
        TrangThaiDonHang.DANG_GIAO,
    ]
    don_dang_xu_ly_hien_tai = tap_don.filter(
        ngay_dat__range=(bat_dau_dt, ket_thuc_dt),
        trang_thai__in=TRANG_THAI_DANG_XU_LY,
    ).count()
    don_dang_xu_ly_ky_truoc = tap_don.filter(
        ngay_dat__range=(ky_truoc_bat_dau_dt, ky_truoc_ket_thuc_dt),
        trang_thai__in=TRANG_THAI_DANG_XU_LY,
    ).count()

    return {
        "revenue": {
            "value": int(doanh_thu_hien_tai),
            "formatted": f"{int(doanh_thu_hien_tai):,}đ".replace(",", "."),
            "pct_change": tinh_phan_tram_thay_doi(doanh_thu_hien_tai, doanh_thu_ky_truoc),
        },
        "orders": {
            "value": so_don_hien_tai,
            "formatted": f"{so_don_hien_tai:,}".replace(",", "."),
            "pct_change": tinh_phan_tram_thay_doi(so_don_hien_tai, so_don_ky_truoc),
        },
        "new_customers": {
            "value": khach_moi_hien_tai,
            "formatted": f"{khach_moi_hien_tai:,}".replace(",", "."),
            "pct_change": tinh_phan_tram_thay_doi(khach_moi_hien_tai, khach_moi_ky_truoc),
        },
        "conversion_rate": {
            "value": ti_le_chuyen_doi_hien_tai,
            "formatted": f"{ti_le_chuyen_doi_hien_tai:.1f}%".replace(".", ",") if ti_le_chuyen_doi_hien_tai is not None else "—",
            # M5-BR05: so sánh tỉ lệ chuyển đổi bằng HIỆU số điểm phần trăm (pp), không phải % tăng trưởng
            "pct_change": round(ti_le_chuyen_doi_hien_tai - ti_le_chuyen_doi_ky_truoc, 1)
            if ti_le_chuyen_doi_hien_tai is not None and ti_le_chuyen_doi_ky_truoc is not None else None,
        },
        "avg_order_value": {
            "value": gia_tri_tb_hien_tai,
            "formatted": f"{gia_tri_tb_hien_tai:,}đ".replace(",", ".") if so_don_ht_hien_tai else "—",
            "pct_change": tinh_phan_tram_thay_doi(gia_tri_tb_hien_tai, gia_tri_tb_ky_truoc),
        },
        "processing_orders": {
            "value": don_dang_xu_ly_hien_tai,
            "formatted": f"{don_dang_xu_ly_hien_tai:,}".replace(",", "."),
            "pct_change": tinh_phan_tram_thay_doi(don_dang_xu_ly_hien_tai, don_dang_xu_ly_ky_truoc),
        },
    }


def lay_chuoi_doanh_thu_theo_thoi_gian(
    khoang_ngay,
    loai_khach=None,
    nhom_theo="auto",
    ma_sp=None,
    tien_tu=None,
    tien_den=None,
    ma_dm=None,
    ma_pttt=None,
    tu_khoa=None,
):
    """
    Biểu đồ doanh thu theo thời gian và số đơn đặt.
    nhom_theo: 'auto' (mặc định) | 'day' | 'week' | 'month' | 'quarter'.
    'auto' theo kỳ báo cáo: mọi kỳ -> ngày; chỉ "Năm nay" -> tháng.
    """
    nhom_theo = xac_dinh_nhom_thoi_gian(khoang_ngay, nhom_theo)
    bat_dau_dt = khoang_ngay["start_dt"]
    ket_thuc_dt = khoang_ngay["end_dt"]

    tap_don_hoan_thanh = DonHang.objects.filter(
        trang_thai=TrangThaiDonHang.HOAN_THANH,
        thoi_diem_hoan_thanh__range=(bat_dau_dt, ket_thuc_dt),
    )
    tap_don_da_dat = DonHang.objects.filter(
        ngay_dat__range=(bat_dau_dt, ket_thuc_dt),
    ).exclude(trang_thai=TrangThaiDonHang.DA_HUY)

    if loai_khach and loai_khach != "ALL":
        tap_don_hoan_thanh = tap_don_hoan_thanh.filter(loai_khach_hang_ap_dung_id=loai_khach)
        tap_don_da_dat = tap_don_da_dat.filter(loai_khach_hang_ap_dung_id=loai_khach)
    tap_don_hoan_thanh = _loc_don_hang(
        tap_don_hoan_thanh, ma_sp, tien_tu, tien_den, ma_dm, ma_pttt, tu_khoa
    )
    tap_don_da_dat = _loc_don_hang(
        tap_don_da_dat, ma_sp, tien_tu, tien_den, ma_dm, ma_pttt, tu_khoa
    )

    ham_cat_ngay = {
        "hour": TruncHour,
        "day": TruncDate,
        "week": TruncWeek,
        "month": TruncMonth,
        "quarter": TruncQuarter,
    }[nhom_theo]

    if ma_sp or ma_dm:
        nguon_doanh_thu = ChiTietDonHang.objects.filter(
            don_hang__in=tap_don_hoan_thanh,
        )
        if ma_sp:
            nguon_doanh_thu = nguon_doanh_thu.filter(bien_the__san_pham_id=ma_sp)
        if ma_dm:
            nguon_doanh_thu = nguon_doanh_thu.filter(
                bien_the__san_pham__danh_muc_id=ma_dm
            )
        doanh_thu_theo_ky = (
            nguon_doanh_thu.annotate(ky=ham_cat_ngay("don_hang__thoi_diem_hoan_thanh"))
            .values("ky")
            .annotate(tong_doanh_thu=Coalesce(Sum("thanh_tien"), Value(Decimal(0))))
            .order_by("ky")
        )
    else:
        doanh_thu_theo_ky = (
            tap_don_hoan_thanh.annotate(ky=ham_cat_ngay("thoi_diem_hoan_thanh"))
            .values("ky")
            .annotate(tong_doanh_thu=Coalesce(Sum("tong_tien_hang"), Value(Decimal(0))))
            .order_by("ky")
        )

    don_theo_ky = (
        tap_don_da_dat.annotate(ky=ham_cat_ngay("ngay_dat"))
        .values("ky")
        .annotate(so_don=Count("ma_dh"))
        .order_by("ky")
    )

    ban_do_doanh_thu = {
        _khoa_ky(dong["ky"], nhom_theo): float(dong["tong_doanh_thu"])
        for dong in doanh_thu_theo_ky
        if dong["ky"] is not None
    }
    ban_do_don = {
        _khoa_ky(dong["ky"], nhom_theo): dong["so_don"]
        for dong in don_theo_ky
        if dong["ky"] is not None
    }

    nhan_bieu_do = []
    du_lieu_trieu = []
    du_lieu_chinh_xac = []
    du_lieu_don = []
    ngay_ket_thuc_hien_thi = khoang_ngay["end_date"]
    if khoang_ngay.get("preset") == "this_year" and nhom_theo == "month":
        # Xem "Năm nay": luôn hiện đủ 12 tháng, tháng chưa tới có giá trị 0
        ngay_ket_thuc_hien_thi = ngay_ket_thuc_hien_thi.replace(month=12, day=31)
    for ngay_dau_ky, nhan in _duyet_cac_ky(
        khoang_ngay["start_date"], ngay_ket_thuc_hien_thi, nhom_theo
    ):
        doanh_thu_tho = float(ban_do_doanh_thu.get(ngay_dau_ky, 0.0))
        nhan_bieu_do.append(nhan)
        du_lieu_trieu.append(round(doanh_thu_tho / 1_000_000, 2))
        du_lieu_chinh_xac.append(int(doanh_thu_tho))
        du_lieu_don.append(ban_do_don.get(ngay_dau_ky, 0))

    return {
        "labels": nhan_bieu_do,
        "revenue_millions": du_lieu_trieu,
        "revenue_exact": du_lieu_chinh_xac,
        "orders_count": du_lieu_don,
        "group_by": nhom_theo,
        "group_label": NHAN_NHOM_THOI_GIAN[nhom_theo],
    }


def lay_ti_trong_loai_khach(
    khoang_ngay,
    ma_sp=None,
    tien_tu=None,
    tien_den=None,
    ma_dm=None,
    ma_pttt=None,
    tu_khoa=None,
):
    """
    Tỉ trọng doanh thu sỉ / lẻ từ các đơn Hoàn thành
    M5-BR08: Khách lẻ vs Khách sỉ (sỉ = mã loại KH LKH002).
    Luôn hiển thị cả hai loại, không lọc theo loại khách đang chọn.
    """
    bat_dau_dt = khoang_ngay["start_dt"]
    ket_thuc_dt = khoang_ngay["end_dt"]

    don_hoan_thanh = _loc_don_hang(
        DonHang.objects.filter(
            trang_thai=TrangThaiDonHang.HOAN_THANH,
            thoi_diem_hoan_thanh__range=(bat_dau_dt, ket_thuc_dt),
        ),
        ma_sp,
        tien_tu,
        tien_den,
        ma_dm,
        ma_pttt,
        tu_khoa,
    )

    if ma_sp or ma_dm:
        truong_ma_loai = "don_hang__loai_khach_hang_ap_dung__ma_loai_kh"
        tap_chi_tiet = ChiTietDonHang.objects.filter(
            don_hang__in=don_hoan_thanh,
        )
        if ma_sp:
            tap_chi_tiet = tap_chi_tiet.filter(bien_the__san_pham_id=ma_sp)
        if ma_dm:
            tap_chi_tiet = tap_chi_tiet.filter(bien_the__san_pham__danh_muc_id=ma_dm)
        tap_thong_ke = tap_chi_tiet.values(truong_ma_loai).annotate(tong=Sum("thanh_tien"))
    else:
        truong_ma_loai = "loai_khach_hang_ap_dung__ma_loai_kh"
        tap_thong_ke = don_hoan_thanh.values(truong_ma_loai).annotate(
            tong=Sum("tong_tien_hang")
        )

    du_lieu = {"Khách sỉ": 0, "Khách lẻ": 0}
    for dong in tap_thong_ke:
        gia_tri = int(dong["tong"] or 0)
        if la_khach_si(dong.get(truong_ma_loai)):
            du_lieu["Khách sỉ"] += gia_tri
        else:
            du_lieu["Khách lẻ"] += gia_tri

    tong_cong = du_lieu["Khách sỉ"] + du_lieu["Khách lẻ"]
    ti_le_si = round((du_lieu["Khách sỉ"] / tong_cong * 100), 1) if tong_cong > 0 else 0.0
    ti_le_le = round(100.0 - ti_le_si, 1) if tong_cong > 0 else 0.0

    if tong_cong >= 1_000_000:
        hien_thi_tong = f"{tong_cong / 1_000_000:.1f} tr".replace(".", ",")
    elif tong_cong > 0:
        hien_thi_tong = f"{tong_cong:,}đ".replace(",", ".")
    else:
        hien_thi_tong = "0đ"

    tong_dinh_dang = f"{tong_cong:,}đ".replace(",", ".")

    return {
        "labels": ["Khách sỉ", "Khách lẻ"],
        "values": [du_lieu["Khách sỉ"], du_lieu["Khách lẻ"]],
        "percentages": [ti_le_si, ti_le_le],
        "formatted_values": [
            f"{du_lieu['Khách sỉ']:,}đ".replace(",", "."),
            f"{du_lieu['Khách lẻ']:,}đ".replace(",", "."),
        ],
        "total": tong_cong,
        "total_display": hien_thi_tong,
        "total_formatted": tong_dinh_dang,
    }


def lay_tom_tat_trang_thai_don(
    khoang_ngay,
    loai_khach=None,
    ma_sp=None,
    tien_tu=None,
    tien_den=None,
    ma_dm=None,
):
    """
    4 nhóm trạng thái đơn hàng (Chờ xác nhận, Đang xử lý, Đã giao, Đã hủy) hiển thị dạng 4 thẻ KPI
    """
    bat_dau_dt = khoang_ngay["start_dt"]
    ket_thuc_dt = khoang_ngay["end_dt"]
    ky_truoc_bat_dau_dt = khoang_ngay["prev_start_dt"]
    ky_truoc_ket_thuc_dt = khoang_ngay["prev_end_dt"]

    tap_hien_tai = DonHang.objects.filter(ngay_dat__range=(bat_dau_dt, ket_thuc_dt))
    tap_ky_truoc = DonHang.objects.filter(ngay_dat__range=(ky_truoc_bat_dau_dt, ky_truoc_ket_thuc_dt))
    if loai_khach and loai_khach != "ALL":
        tap_hien_tai = tap_hien_tai.filter(loai_khach_hang_ap_dung_id=loai_khach)
        tap_ky_truoc = tap_ky_truoc.filter(loai_khach_hang_ap_dung_id=loai_khach)
    tap_hien_tai = _loc_don_hang(tap_hien_tai, ma_sp, tien_tu, tien_den, ma_dm)
    tap_ky_truoc = _loc_don_hang(tap_ky_truoc, ma_sp, tien_tu, tien_den, ma_dm)

    dem_hien_tai = dict(
        tap_hien_tai.values("trang_thai").annotate(so_luong=Count("ma_dh")).values_list("trang_thai", "so_luong")
    )
    dem_ky_truoc = dict(
        tap_ky_truoc.values("trang_thai").annotate(so_luong=Count("ma_dh")).values_list("trang_thai", "so_luong")
    )

    cac_nhom = [
        {
            "key": "pending",
            "label": "Chờ xác nhận",
            "statuses": [TrangThaiDonHang.CHO_XAC_NHAN],
            "color": "#d9822b",
        },
        {
            "key": "processing",
            "label": "Đang xử lý",
            "statuses": [
                TrangThaiDonHang.DA_XAC_NHAN,
                TrangThaiDonHang.DANG_CHUAN_BI,
                TrangThaiDonHang.CHO_BO_SUNG,
                TrangThaiDonHang.SAN_SANG_GIAO,
                TrangThaiDonHang.DANG_GIAO,
            ],
            "color": "#4a7c9b",
        },
        {
            "key": "delivered",
            "label": "Đã giao",
            "statuses": [TrangThaiDonHang.GIAO_THANH_CONG, TrangThaiDonHang.HOAN_THANH],
            "color": "#4d8c57",
        },
        {
            "key": "cancelled",
            "label": "Đã hủy",
            "statuses": [TrangThaiDonHang.DA_HUY],
            "color": "#c54a4a",
        },
    ]

    ket_qua = []
    for nhom in cac_nhom:
        so_luong_hien_tai = sum(dem_hien_tai.get(trang_thai, 0) for trang_thai in nhom["statuses"])
        so_luong_ky_truoc = sum(dem_ky_truoc.get(trang_thai, 0) for trang_thai in nhom["statuses"])
        phan_tram_thay_doi = tinh_phan_tram_thay_doi(so_luong_hien_tai, so_luong_ky_truoc)
        ket_qua.append({
            "key": nhom["key"],
            "label": nhom["label"],
            "count": so_luong_hien_tai,
            "formatted": f"{so_luong_hien_tai:,}".replace(",", "."),
            "pct_change": phan_tram_thay_doi,
            "color": nhom["color"],
        })

    return ket_qua


def lay_phan_bo_trang_thai_don(
    khoang_ngay,
    loai_khach=None,
    ma_sp=None,
    tien_tu=None,
    tien_den=None,
    ma_dm=None,
):
    """
    Thống kê đơn hàng theo 9 trạng thái (M5-UC01, M5-UC03)
    """
    bat_dau_dt = khoang_ngay["start_dt"]
    ket_thuc_dt = khoang_ngay["end_dt"]

    tap_don = DonHang.objects.filter(ngay_dat__range=(bat_dau_dt, ket_thuc_dt))
    if loai_khach and loai_khach != "ALL":
        tap_don = tap_don.filter(loai_khach_hang_ap_dung_id=loai_khach)
    tap_don = _loc_don_hang(tap_don, ma_sp, tien_tu, tien_den, ma_dm)

    so_luong_theo_trang_thai = dict(
        tap_don.values("trang_thai").annotate(so_luong=Count("ma_dh")).values_list("trang_thai", "so_luong")
    )

    CAU_HINH_TRANG_THAI_DON = [
        {"key": TrangThaiDonHang.CHO_XAC_NHAN, "label": "Chờ xác nhận", "color": "#d9822b"},
        {"key": TrangThaiDonHang.DA_XAC_NHAN, "label": "Đã xác nhận", "color": "#4a7c9b"},
        {"key": TrangThaiDonHang.DANG_CHUAN_BI, "label": "Đang chuẩn bị hàng", "color": "#4a7c9b"},
        {"key": TrangThaiDonHang.CHO_BO_SUNG, "label": "Chờ bổ sung hàng", "color": "#4a7c9b"},
        {"key": TrangThaiDonHang.SAN_SANG_GIAO, "label": "Sẵn sàng giao", "color": "#4a7c9b"},
        {"key": TrangThaiDonHang.DANG_GIAO, "label": "Đang giao", "color": "#4a7c9b"},
        {"key": TrangThaiDonHang.GIAO_THANH_CONG, "label": "Giao thành công", "color": "#4d8c57"},
        {"key": TrangThaiDonHang.HOAN_THANH, "label": "Hoàn thành", "color": "#4d8c57"},
        {"key": TrangThaiDonHang.DA_HUY, "label": "Đã hủy", "color": "#c54a4a"},
    ]

    tong_so_don = sum(so_luong_theo_trang_thai.values()) if so_luong_theo_trang_thai else 0

    ket_qua = []
    for trang_thai in CAU_HINH_TRANG_THAI_DON:
        so_luong = so_luong_theo_trang_thai.get(trang_thai["key"], 0)
        ti_le = round((so_luong / tong_so_don) * 100, 1) if tong_so_don > 0 and so_luong > 0 else 0
        ket_qua.append({
            "key": trang_thai["key"],
            "label": trang_thai["label"],
            "count": so_luong,
            "pct": ti_le,
            "color": trang_thai["color"],
        })

    return ket_qua


def lay_san_pham_ban_chay(
    khoang_ngay,
    so_luong_top=5,
    sap_xep_theo="sl",
    cap_nhom="variant",
    ma_dm=None,
    loai_khach=None,
    ma_sp=None,
    tien_tu=None,
    tien_den=None,
    ma_pttt=None,
    tu_khoa=None,
):
    """
    Quy tắc M5-BR03:
    - Chỉ tính trên đơn HOAN_THANH
    - Xếp hạng theo SL bán (sl) hoặc Doanh thu (revenue); đồng hạng thì xếp theo tiêu chí còn lại
    - Doanh thu ở đây là TIỀN HÀNG (CT_DONHANG.thanh_tien), không gồm phí vận chuyển
    - Giá bán TB = doanh thu / số lượng
    - Áp dụng đủ bộ lọc, kể cả ô tìm kiếm q
    """
    bat_dau_dt = khoang_ngay["start_dt"]
    ket_thuc_dt = khoang_ngay["end_dt"]

    tap_don = DonHang.objects.filter(
        trang_thai=TrangThaiDonHang.HOAN_THANH,
        thoi_diem_hoan_thanh__range=(bat_dau_dt, ket_thuc_dt),
    )
    if loai_khach and loai_khach != "ALL":
        tap_don = tap_don.filter(loai_khach_hang_ap_dung_id=loai_khach)
    tap_don = _loc_don_hang(
        tap_don, ma_sp, tien_tu, tien_den, ma_dm, ma_pttt, tu_khoa
    )

    tap_chi_tiet = ChiTietDonHang.objects.filter(don_hang__in=tap_don)
    if ma_dm:
        tap_chi_tiet = tap_chi_tiet.filter(bien_the__san_pham__danh_muc_id=ma_dm)
    if ma_sp:
        tap_chi_tiet = tap_chi_tiet.filter(bien_the__san_pham_id=ma_sp)

    tong_doanh_thu_tat_ca = tap_chi_tiet.aggregate(
        tong=Coalesce(Sum("thanh_tien"), Value(Decimal(0)))
    )["tong"]

    if cap_nhom == "product":
        danh_sach_nhom = (
            tap_chi_tiet.values(
                "bien_the__san_pham__ma_sp",
                "bien_the__san_pham__ten_sp",
                "bien_the__san_pham__danh_muc__ten_dm",
            )
            .annotate(
                tong_so_luong=Sum("so_luong"),
                tong_doanh_thu=Sum("thanh_tien"),
                so_don=Count("don_hang", distinct=True),
                thoi_diem_don_gan_nhat=models.Max("don_hang__thoi_diem_hoan_thanh"),
            )
        )
    else:
        danh_sach_nhom = (
            tap_chi_tiet.values(
                "bien_the__ma_bien_the",
                "bien_the__san_pham__ma_sp",
                "bien_the__san_pham__ten_sp",
                "bien_the__huong_vi",
                "bien_the__quy_cach",
                "bien_the__san_pham__danh_muc__ten_dm",
                "bien_the__gia_ban_le",
            )
            .annotate(
                tong_so_luong=Sum("so_luong"),
                tong_doanh_thu=Sum("thanh_tien"),
                so_don=Count("don_hang", distinct=True),
                thoi_diem_don_gan_nhat=models.Max("don_hang__thoi_diem_hoan_thanh"),
            )
        )

    if sap_xep_theo == "revenue":
        danh_sach_nhom = danh_sach_nhom.order_by("-tong_doanh_thu", "-tong_so_luong")
    else:
        danh_sach_nhom = danh_sach_nhom.order_by("-tong_so_luong", "-tong_doanh_thu")

    if so_luong_top:
        danh_sach_nhom = danh_sach_nhom[:so_luong_top]

    ket_qua = []
    for thu_hang, muc in enumerate(danh_sach_nhom, start=1):
        doanh_thu = int(muc["tong_doanh_thu"] or 0)
        so_luong = int(muc["tong_so_luong"] or 0)
        ti_trong = (
            round((doanh_thu / float(tong_doanh_thu_tat_ca) * 100), 1)
            if tong_doanh_thu_tat_ca > 0
            else 0.0
        )
        gia_ban_tb = int(doanh_thu / so_luong) if so_luong > 0 else int(muc.get("bien_the__gia_ban_le") or 0)

        if cap_nhom == "product":
            ten_hien_thi = muc["bien_the__san_pham__ten_sp"]
            quy_cach_hien_thi = "-"
            ma_hien_thi = muc["bien_the__san_pham__ma_sp"]
            ma_san_pham = muc["bien_the__san_pham__ma_sp"]
        else:
            ten_sp = (muc["bien_the__san_pham__ten_sp"] or "").strip()
            huong_vi = (muc["bien_the__huong_vi"] or "").strip()
            quy_cach = (muc["bien_the__quy_cach"] or "").strip()
            cac_phan = [phan for phan in (huong_vi, quy_cach) if phan and phan != "-"]
            quy_cach_hien_thi = " · ".join(cac_phan) if cac_phan else "-"
            ten_hien_thi = ten_sp
            ma_hien_thi = muc["bien_the__ma_bien_the"]
            ma_san_pham = muc.get("bien_the__san_pham__ma_sp") or ""

        thoi_diem_gan_nhat = muc.get("thoi_diem_don_gan_nhat")
        chuoi_thoi_diem_gan_nhat = (
            timezone.localtime(thoi_diem_gan_nhat).strftime("%d/%m/%Y %H:%M")
            if thoi_diem_gan_nhat
            else "-"
        )
        so_don = int(muc.get("so_don") or 0)

        ket_qua.append({
            "rank": thu_hang,
            "code": ma_hien_thi,
            "product_code": ma_san_pham,
            "name": ten_hien_thi,
            "category": muc["bien_the__san_pham__danh_muc__ten_dm"],
            "spec": quy_cach_hien_thi,
            # "price" = Giá bán TB (doanh thu / số lượng), không phải đơn giá niêm yết
            "price": f"{gia_ban_tb:,}đ".replace(",", "."),
            "price_raw": gia_ban_tb,
            "qty": so_luong,
            "qty_formatted": f"{so_luong:,}".replace(",", "."),
            "order_count": so_don,
            "order_count_formatted": f"{so_don:,}".replace(",", "."),
            "revenue": doanh_thu,
            "revenue_raw": doanh_thu,
            "revenue_formatted": f"{doanh_thu:,}đ".replace(",", "."),
            "percentage": ti_trong,
            "latest_order_time": chuoi_thoi_diem_gan_nhat,
        })

    return ket_qua


def lay_san_pham_ban_gan_day(
    gioi_han=10,
    ma_dm=None,
    ma_sp=None,
    khoang_ngay=None,
    loai_khach=None,
    ma_pttt=None,
    tien_tu=None,
    tien_den=None,
    tu_khoa=None,
):
    """
    Quy tắc M5-BR15 - Giao dịch bán gần đây:
    - Mỗi dòng là một dòng hàng của đơn đặt gần nhất, không gồm đơn hủy (-ngay_dat)
    - Gồm cả đơn chưa hoàn thành nên có cột trạng thái đơn
    - Áp dụng đủ bộ lọc báo cáo đang chọn, kể cả ô tìm kiếm q
    """
    tap_don = DonHang.objects.exclude(trang_thai=TrangThaiDonHang.DA_HUY)
    if khoang_ngay:
        tap_don = tap_don.filter(
            ngay_dat__range=(khoang_ngay["start_dt"], khoang_ngay["end_dt"])
        )
    if loai_khach and loai_khach != "ALL":
        tap_don = tap_don.filter(loai_khach_hang_ap_dung_id=loai_khach)
    tap_don = _loc_don_hang(
        tap_don, ma_sp, tien_tu, tien_den, ma_dm, ma_pttt, tu_khoa
    )

    tap_chi_tiet = (
        ChiTietDonHang.objects.filter(don_hang__in=tap_don)
        .select_related(
            "don_hang",
            "don_hang__loai_khach_hang_ap_dung",
            "bien_the",
            "bien_the__san_pham",
            "bien_the__san_pham__danh_muc",
        )
        .order_by("-don_hang__ngay_dat", "don_hang__ma_dh", "pk")
    )
    if ma_dm:
        tap_chi_tiet = tap_chi_tiet.filter(bien_the__san_pham__danh_muc_id=ma_dm)
    if ma_sp:
        tap_chi_tiet = tap_chi_tiet.filter(bien_the__san_pham_id=ma_sp)

    if gioi_han:
        tap_chi_tiet = tap_chi_tiet[:gioi_han]

    ket_qua = []
    for dong in tap_chi_tiet:
        loai_kh = dong.don_hang.loai_khach_hang_ap_dung
        la_si = la_khach_si(getattr(loai_kh, "ma_loai_kh", None))

        ten_sp = (dong.bien_the.san_pham.ten_sp or "").strip()
        huong_vi = (dong.bien_the.huong_vi or "").strip()
        quy_cach = (dong.bien_the.quy_cach or "").strip()
        cac_phan = [phan for phan in (huong_vi, quy_cach) if phan and phan != "-"]
        bien_the_hien_thi = " · ".join(cac_phan) if cac_phan else "-"

        ket_qua.append({
            "order_code": dong.don_hang.ma_dh,
            "order_status": _nhan_trang_thai_don(dong.don_hang),
            "order_status_key": dong.don_hang.trang_thai,
            "product_code": dong.bien_the.san_pham.ma_sp,
            "product_name": ten_sp,
            "category": dong.bien_the.san_pham.danh_muc.ten_dm if dong.bien_the.san_pham.danh_muc else "-",
            "spec": bien_the_hien_thi,
            "unit_price": int(dong.don_gia),
            "unit_price_raw": int(dong.don_gia),
            "unit_price_formatted": f"{int(dong.don_gia):,}đ".replace(",", "."),
            "qty": dong.so_luong,
            "amount": int(dong.thanh_tien),
            "amount_raw": int(dong.thanh_tien),
            "amount_formatted": f"{int(dong.thanh_tien):,}đ".replace(",", "."),
            "customer_type": "Sỉ" if la_si else "Lẻ",
            "is_si": la_si,
            "order_time": timezone.localtime(dong.don_hang.ngay_dat).strftime("%d/%m %H:%M"),
            "full_time": timezone.localtime(dong.don_hang.ngay_dat).strftime("%d/%m/%Y %H:%M"),
        })

    return ket_qua


def lay_doanh_thu_theo_khu_vuc(
    khoang_ngay,
    loai_khach=None,
    ma_sp=None,
    tien_tu=None,
    tien_den=None,
    ma_dm=None,
    ma_pttt=None,
    tu_khoa=None,
):
    """
    Quy tắc M5-BR07 - Doanh thu theo khu vực:
    - Nhóm theo Tỉnh/Thành nhận hàng từ các đơn Hoàn thành; 'Chưa xác định' nếu tỉnh thành null
    - Doanh thu = tiền hàng (không gồm phí vận chuyển) khi không lọc sản phẩm/danh mục;
      khi có lọc sản phẩm/danh mục chỉ tính tiền hàng của các dòng khớp (xem co_so_doanh_thu)
    - Cột: số đơn HT, số khách, doanh thu, TB/đơn, % tổng, so với kỳ trước
    """
    bat_dau_dt = khoang_ngay["start_dt"]
    ket_thuc_dt = khoang_ngay["end_dt"]
    ky_truoc_bat_dau_dt = khoang_ngay["prev_start_dt"]
    ky_truoc_ket_thuc_dt = khoang_ngay["prev_end_dt"]

    tap_hien_tai = DonHang.objects.filter(
        trang_thai=TrangThaiDonHang.HOAN_THANH,
        thoi_diem_hoan_thanh__range=(bat_dau_dt, ket_thuc_dt),
    )
    tap_ky_truoc = DonHang.objects.filter(
        trang_thai=TrangThaiDonHang.HOAN_THANH,
        thoi_diem_hoan_thanh__range=(ky_truoc_bat_dau_dt, ky_truoc_ket_thuc_dt),
    )

    if loai_khach and loai_khach != "ALL":
        tap_hien_tai = tap_hien_tai.filter(loai_khach_hang_ap_dung_id=loai_khach)
        tap_ky_truoc = tap_ky_truoc.filter(loai_khach_hang_ap_dung_id=loai_khach)

    tap_hien_tai = _loc_don_hang(
        tap_hien_tai, ma_sp, tien_tu, tien_den, ma_dm, ma_pttt, tu_khoa
    )
    tap_ky_truoc = _loc_don_hang(
        tap_ky_truoc, ma_sp, tien_tu, tien_den, ma_dm, ma_pttt, tu_khoa
    )
    if ma_sp or ma_dm:
        nguon_hien_tai = ChiTietDonHang.objects.filter(
            don_hang__in=tap_hien_tai,
        )
        nguon_ky_truoc = ChiTietDonHang.objects.filter(
            don_hang__in=tap_ky_truoc,
        )
        if ma_sp:
            nguon_hien_tai = nguon_hien_tai.filter(bien_the__san_pham_id=ma_sp)
            nguon_ky_truoc = nguon_ky_truoc.filter(bien_the__san_pham_id=ma_sp)
        if ma_dm:
            nguon_hien_tai = nguon_hien_tai.filter(
                bien_the__san_pham__danh_muc_id=ma_dm
            )
            nguon_ky_truoc = nguon_ky_truoc.filter(
                bien_the__san_pham__danh_muc_id=ma_dm
            )
        tong_doanh_thu = nguon_hien_tai.aggregate(
            tong=Coalesce(Sum("thanh_tien"), Value(Decimal(0)))
        )["tong"]
        thong_ke_hien_tai = list(
            nguon_hien_tai.values("don_hang__tinh_thanh__ten_tinh")
            .annotate(
                so_don=Count("don_hang_id", distinct=True),
                so_khach=Count("don_hang__khach_hang", distinct=True),
                doanh_thu=Sum("thanh_tien"),
            )
            .order_by("-doanh_thu")
        )
        thong_ke_ky_truoc = dict(
            nguon_ky_truoc.values("don_hang__tinh_thanh__ten_tinh")
            .annotate(doanh_thu=Sum("thanh_tien"))
            .values_list("don_hang__tinh_thanh__ten_tinh", "doanh_thu")
        )
        khoa_tinh = "don_hang__tinh_thanh__ten_tinh"
    else:
        tong_doanh_thu = tap_hien_tai.aggregate(
            tong=Coalesce(Sum("tong_tien_hang"), Value(Decimal(0)))
        )["tong"]
        thong_ke_hien_tai = list(
            tap_hien_tai.values("tinh_thanh__ten_tinh")
            .annotate(
                so_don=Count("ma_dh"),
                so_khach=Count("khach_hang", distinct=True),
                doanh_thu=Sum("tong_tien_hang"),
            )
            .order_by("-doanh_thu")
        )
        thong_ke_ky_truoc = dict(
            tap_ky_truoc.values("tinh_thanh__ten_tinh")
            .annotate(doanh_thu=Sum("tong_tien_hang"))
            .values_list("tinh_thanh__ten_tinh", "doanh_thu")
        )
        khoa_tinh = "tinh_thanh__ten_tinh"

    doanh_thu_cao_nhat = thong_ke_hien_tai[0]["doanh_thu"] if thong_ke_hien_tai else Decimal(1)
    if not doanh_thu_cao_nhat or doanh_thu_cao_nhat == 0:
        doanh_thu_cao_nhat = Decimal(1)

    ket_qua = []
    for dong in thong_ke_hien_tai:
        ten_tinh = dong[khoa_tinh] or "Chưa xác định"
        doanh_thu = int(dong["doanh_thu"] or 0)
        so_don = dong["so_don"]  # Khi có ma_sp/ma_dm: số đơn thực có dòng hàng khớp (Count distinct don_hang_id từ ChiTietDonHang) -> đúng
        tb_moi_don = int(doanh_thu / so_don) if so_don > 0 else 0
        phan_tram_tong = round((doanh_thu / float(tong_doanh_thu) * 100), 1) if tong_doanh_thu > 0 else 0.0

        doanh_thu_ky_truoc = int(thong_ke_ky_truoc.get(dong[khoa_tinh], 0) or 0)
        phan_tram_thay_doi = tinh_phan_tram_thay_doi(doanh_thu, doanh_thu_ky_truoc)
        phan_tram_thanh = round((doanh_thu / float(doanh_thu_cao_nhat)) * 100, 1)

        ket_qua.append({
            "province": ten_tinh,
            "order_count": so_don,
            "customer_count": dong["so_khach"],
            "revenue": doanh_thu,
            "revenue_raw": doanh_thu,
            "revenue_formatted": f"{doanh_thu:,}đ".replace(",", "."),
            "avg_per_order": f"{tb_moi_don:,}đ".replace(",", "."),
            "avg_per_order_raw": tb_moi_don,
            "pct_total": f"{phan_tram_tong:.1f}%".replace(".", ","),
            "pct_change": phan_tram_thay_doi,
            "bar_pct": phan_tram_thanh,
        })

    return ket_qua


def lay_chi_tiet_don_hang(
    khoang_ngay,
    loai_khach=None,
    ma_pttt=None,
    tu_khoa=None,
    trang=1,
    kich_thuoc_trang=10,
    ma_sp=None,
    tien_tu=None,
    tien_den=None,
    ma_dm=None,
    sap_xep_theo="completion_time",
    chieu_sap_xep="desc",
):
    """
    Quy tắc M5-BR06: Bảng chi tiết doanh thu
    - Các đơn Hoàn thành trong kỳ
    - Cột: Mã đơn, Ngày HT, Khách hàng, Loại KH, PTTT, Tiền hàng, Vận chuyển, Tổng TT, Hoàn tiền, Doanh thu thuần
    """
    bat_dau_dt = khoang_ngay["start_dt"]
    ket_thuc_dt = khoang_ngay["end_dt"]

    tap_don = (
        DonHang.objects.filter(
            trang_thai=TrangThaiDonHang.HOAN_THANH,
            thoi_diem_hoan_thanh__range=(bat_dau_dt, ket_thuc_dt),
        )
        .select_related("khach_hang", "loai_khach_hang_ap_dung", "phuong_thuc_thanh_toan")
        .prefetch_related("chi_tiet__bien_the__san_pham")
    )

    if loai_khach and loai_khach != "ALL":
        tap_don = tap_don.filter(loai_khach_hang_ap_dung_id=loai_khach)
    tap_don = _loc_don_hang(
        tap_don, ma_sp, tien_tu, tien_den, ma_dm, ma_pttt, tu_khoa
    )

    cac_truong_sap_xep = {
        "order_code": "ma_dh",
        "completion_time": "thoi_diem_hoan_thanh",
        "customer_name": "khach_hang__ho_ten",
        "customer_type": "loai_khach_hang_ap_dung__ten_loai_kh",
        "total": "tong_thanh_toan",
    }
    truong_sap_xep = cac_truong_sap_xep.get(sap_xep_theo, "thoi_diem_hoan_thanh")
    tien_to_sap_xep = "-" if chieu_sap_xep != "asc" else ""
    tap_don = tap_don.order_by(f"{tien_to_sap_xep}{truong_sap_xep}", "ma_dh")

    tong_ban_ghi = tap_don.count()
    if kich_thuoc_trang:
        tong_so_trang = max(1, (tong_ban_ghi + kich_thuoc_trang - 1) // kich_thuoc_trang)
        trang = max(1, min(trang, tong_so_trang))
        vi_tri_bat_dau = (trang - 1) * kich_thuoc_trang
        don_tren_trang = tap_don[vi_tri_bat_dau: vi_tri_bat_dau + kich_thuoc_trang]
    else:
        tong_so_trang = 1
        trang = 1
        don_tren_trang = tap_don

    # Tính tổng cộng cho footer
    if ma_sp or ma_dm:
        dong_khop = ChiTietDonHang.objects.filter(don_hang__in=tap_don)
        if ma_sp:
            dong_khop = dong_khop.filter(bien_the__san_pham_id=ma_sp)
        if ma_dm:
            dong_khop = dong_khop.filter(bien_the__san_pham__danh_muc_id=ma_dm)

        tong_hop = dong_khop.aggregate(
            tong_sl=Coalesce(Sum("so_luong"), Value(0)),
            tong_thanh_tien=Coalesce(Sum("thanh_tien"), Value(Decimal(0))),
        )
        tong_sl = tong_hop["tong_sl"]
        tong_tien_hang = tong_hop["tong_thanh_tien"]
        tong_phi_vc = Decimal(0)
        tong_thanh_toan = tong_tien_hang
    else:
        tom_tat = tap_don.aggregate(
            tong_hang=Coalesce(Sum("tong_tien_hang"), Value(Decimal(0))),
            tong_vc=Coalesce(Sum("phi_van_chuyen"), Value(Decimal(0))),
            tong_tt=Coalesce(Sum("tong_thanh_toan"), Value(Decimal(0))),
        )
        tong_sl = ChiTietDonHang.objects.filter(don_hang__in=tap_don).aggregate(
            tong=Coalesce(Sum("so_luong"), Value(0))
        )["tong"]
        tong_tien_hang = tom_tat["tong_hang"]
        tong_phi_vc = tom_tat["tong_vc"]
        tong_thanh_toan = tom_tat["tong_tt"]

    danh_sach_don = []
    for don_hang in don_tren_trang:
        loai_kh = don_hang.loai_khach_hang_ap_dung
        la_si = la_khach_si(getattr(loai_kh, "ma_loai_kh", None))

        tat_ca_dong = list(don_hang.chi_tiet.all())
        if ma_sp:
            cac_dong = [
                dong for dong in tat_ca_dong
                if dong.bien_the and dong.bien_the.san_pham_id == ma_sp
            ]
        elif ma_dm:
            cac_dong = [
                dong for dong in tat_ca_dong
                if dong.bien_the and dong.bien_the.san_pham and dong.bien_the.san_pham.danh_muc_id == ma_dm
            ]
        else:
            cac_dong = tat_ca_dong

        if ma_sp or ma_dm:
            tong_so_luong = sum(dong.so_luong for dong in cac_dong)
            tien_hang_tho = int(sum(dong.thanh_tien for dong in cac_dong))
            phi_vc_tho = 0
            tong_tt_tho = tien_hang_tho
        else:
            tong_so_luong = sum(dong.so_luong for dong in cac_dong)
            tien_hang_tho = int(don_hang.tong_tien_hang)
            phi_vc_tho = int(don_hang.phi_van_chuyen)
            tong_tt_tho = int(don_hang.tong_thanh_toan)

        hoan_tien = 0  # Giữ chỗ chờ tích hợp M4 (hoàn tiền)
        doanh_thu_thuan = tien_hang_tho - hoan_tien

        danh_sach_don.append({
            "order_code": don_hang.ma_dh,
            "completion_time": (
                timezone.localtime(don_hang.thoi_diem_hoan_thanh).strftime("%d/%m/%Y %H:%M")
                if don_hang.thoi_diem_hoan_thanh
                else "-"
            ),
            "customer_name": don_hang.khach_hang.ho_ten if don_hang.khach_hang else don_hang.ho_ten_nguoi_nhan,
            "customer_code": don_hang.khach_hang.ma_kh if don_hang.khach_hang else "",
            "customer_type": "Khách sỉ" if la_si else "Khách lẻ",
            "is_si": la_si,
            "payment_method": don_hang.phuong_thuc_thanh_toan.ten_pttt if don_hang.phuong_thuc_thanh_toan else "Không xác định",
            "quantity": tong_so_luong,
            "quantity_formatted": f"{tong_so_luong:,}".replace(",", "."),
            "subtotal": f"{tien_hang_tho:,}đ".replace(",", "."),
            "subtotal_raw": tien_hang_tho,
            "shipping_fee": f"{phi_vc_tho:,}đ".replace(",", "."),
            "shipping_fee_raw": phi_vc_tho,
            "total_payment": f"{tong_tt_tho:,}đ".replace(",", "."),
            "total_payment_raw": tong_tt_tho,
            "refund": f"{hoan_tien:,}đ".replace(",", "."),
            "net_revenue": f"{doanh_thu_thuan:,}đ".replace(",", "."),
            "line_items": [
                {
                    "product_name": (
                        dong.bien_the.san_pham.ten_sp
                        if (dong.bien_the and dong.bien_the.san_pham)
                        else "Sản phẩm"
                    ),
                    "product_code": (
                        dong.bien_the.san_pham.ma_sp
                        if (dong.bien_the and dong.bien_the.san_pham)
                        else ""
                    ),
                    "variant": (
                        f"{dong.bien_the.huong_vi} · {dong.bien_the.quy_cach}".strip(" ·")
                        if dong.bien_the
                        else ""
                    ),
                    "quantity": dong.so_luong,
                    "unit_price": f"{int(dong.don_gia):,}đ".replace(",", "."),
                    "amount": f"{int(dong.thanh_tien):,}đ".replace(",", "."),
                }
                for dong in cac_dong
            ],
        })

    return {
        "items": danh_sach_don,
        "total_records": tong_ban_ghi,
        "total_pages": tong_so_trang,
        "current_page": trang,
        "page_size": kich_thuoc_trang,
        "summary": {
            "sum_quantity": f"{int(tong_sl):,}".replace(",", "."),
            "sum_subtotal": f"{int(tong_tien_hang):,}đ".replace(",", "."),
            "sum_shipping": f"{int(tong_phi_vc):,}đ".replace(",", "."),
            "sum_total": f"{int(tong_thanh_toan):,}đ".replace(",", "."),
            "sum_refund": "0đ",
            "sum_net_revenue": f"{int(tong_tien_hang):,}đ".replace(",", "."),
        },
    }
