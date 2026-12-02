import csv
import io
from datetime import date
from decimal import Decimal
from django.test import TestCase, Client
from django.utils import timezone

from customers.models import KhachHang, LoaiKhachHang, NhanVien, TaiKhoan
from orders.models import (
    DonHang,
    ChiTietDonHang,
    TrangThaiDonHang,
    TrangThaiThanhToan,
    TinhThanh,
    PhuongThucThanhToan,
)
from products.models import DanhMucSanPham, DonViTinh, SanPham, BienTheSanPham
from reports.models import NhatKyXuatBaoCao
from reports import services


class KiemThuBaoCaoModule5TestCase(TestCase):
    def setUp(self):
        self.thoi_diem_hien_tai = timezone.localtime()

        # 1. Thiết lập LoaiKhachHang & TaiKhoan
        self.loai_le = LoaiKhachHang.objects.get(
            ma_loai_kh="LKH001"
        )
        self.loai_si = LoaiKhachHang.objects.get(
            ma_loai_kh="LKH002"
        )

        self.tai_khoan_quan_ly = TaiKhoan.objects.create(
            ma_tk="TK001",
            email="manager@quythu.vn",
            vai_tro=TaiKhoan.VaiTro.MANAGER,
        )
        NhanVien.objects.create(
            ma_nv="NV001",
            tai_khoan=self.tai_khoan_quan_ly,
            ho_ten="Quản lý kiểm thử",
        )
        self.tai_khoan_khach = TaiKhoan.objects.create(
            ma_tk="TK002",
            email="cust1@gmail.com",
            vai_tro=TaiKhoan.VaiTro.CUSTOMER,
        )
        self.khach_hang = KhachHang.objects.create(
            ma_kh="KH001",
            tai_khoan=self.tai_khoan_khach,
            loai_khach_hang=self.loai_le,
            ho_ten="Nguyễn Văn A",
            so_dien_thoai="0901234567",
        )

        # 2. Thiết lập TinhThanh & PTTT
        self.tinh_da_nang = TinhThanh.objects.get(
            ma_tinh="TT021"
        )
        self.pttt = PhuongThucThanhToan.objects.get(
            ma_pttt="PT001"
        )

        # 3. Thiết lập Sản phẩm & Biến thể
        self.danh_muc = DanhMucSanPham.objects.create(ma_dm="DM01", ten_dm="Bánh dừa nướng")
        self.san_pham = SanPham.objects.create(ma_sp="SP01", danh_muc=self.danh_muc, ten_sp="Bánh dừa nướng Quý Thu")

        self.bien_the_1 = BienTheSanPham.objects.create(
            ma_bien_the="BT01",
            san_pham=self.san_pham,
            huong_vi="Truyền thống",
            quy_cach="120g",
            barcode="89300001",
            gia_ban_le=Decimal("15000"),
        )
        self.bien_the_2 = BienTheSanPham.objects.create(
            ma_bien_the="BT02",
            san_pham=self.san_pham,
            huong_vi="Mè đen",
            quy_cach="150g",
            barcode="89300002",
            gia_ban_le=Decimal("20000"),
        )

        # 4. Tạo các đơn hàng mẫu
        # Đơn 1: HOAN_THANH, tiền hàng 80.000đ + phí ship 20.000đ = 100.000đ
        self.don_hang_1 = DonHang.objects.create(
            ma_dh="DH001",
            khach_hang=self.khach_hang,
            loai_khach_hang_ap_dung=self.loai_le,
            ho_ten_nguoi_nhan="Nguyễn Văn A",
            sdt_nguoi_nhan="0901234567",
            dia_chi_giao_hang="123 Hải Phòng, Đà Nẵng",
            tinh_thanh=self.tinh_da_nang,
            tong_tien_hang=Decimal("80000"),
            phi_van_chuyen=Decimal("20000"),
            tong_thanh_toan=Decimal("100000"),
            phuong_thuc_thanh_toan=self.pttt,
            trang_thai_thanh_toan=TrangThaiThanhToan.DA_THANH_TOAN,
            trang_thai=TrangThaiDonHang.HOAN_THANH,
            ngay_dat=self.thoi_diem_hien_tai,
            thoi_diem_hoan_thanh=self.thoi_diem_hien_tai,
        )
        ChiTietDonHang.objects.create(
            ma_ctdh="CT001",
            don_hang=self.don_hang_1,
            bien_the=self.bien_the_1,
            so_luong=4,
            don_gia=Decimal("15000"),
            thanh_tien=Decimal("60000"),
            loai_gia_ap_dung="GIA_LE",
        )
        ChiTietDonHang.objects.create(
            ma_ctdh="CT002",
            don_hang=self.don_hang_1,
            bien_the=self.bien_the_2,
            so_luong=1,
            don_gia=Decimal("20000"),
            thanh_tien=Decimal("20000"),
            loai_gia_ap_dung="GIA_LE",
        )

        # Đơn 2: DANG_CHUAN_BI (đang xử lý), 50.000đ
        self.don_hang_2 = DonHang.objects.create(
            ma_dh="DH002",
            khach_hang=self.khach_hang,
            loai_khach_hang_ap_dung=self.loai_le,
            ho_ten_nguoi_nhan="Nguyễn Văn A",
            sdt_nguoi_nhan="0901234567",
            dia_chi_giao_hang="123 Hải Phòng, Đà Nẵng",
            tinh_thanh=self.tinh_da_nang,
            tong_tien_hang=Decimal("30000"),
            phi_van_chuyen=Decimal("20000"),
            tong_thanh_toan=Decimal("50000"),
            phuong_thuc_thanh_toan=self.pttt,
            trang_thai_thanh_toan=TrangThaiThanhToan.CHUA_THANH_TOAN,
            trang_thai=TrangThaiDonHang.DANG_CHUAN_BI,
            ngay_dat=self.thoi_diem_hien_tai,
        )

        # Đơn 3: DA_HUY (không được tính doanh thu hoặc tổng đơn đặt hợp lệ)
        self.don_hang_3 = DonHang.objects.create(
            ma_dh="DH003",
            khach_hang=self.khach_hang,
            loai_khach_hang_ap_dung=self.loai_le,
            ho_ten_nguoi_nhan="Nguyễn Văn A",
            sdt_nguoi_nhan="0901234567",
            dia_chi_giao_hang="123 Hải Phòng, Đà Nẵng",
            tinh_thanh=self.tinh_da_nang,
            tong_tien_hang=Decimal("30000"),
            phi_van_chuyen=Decimal("20000"),
            tong_thanh_toan=Decimal("50000"),
            phuong_thuc_thanh_toan=self.pttt,
            trang_thai_thanh_toan=TrangThaiThanhToan.CHUA_THANH_TOAN,
            trang_thai=TrangThaiDonHang.DA_HUY,
            ngay_dat=self.thoi_diem_hien_tai,
        )

    def test_m5_br01_tinh_doanh_thu(self):
        """M5-BR01: Chỉ tính doanh thu đơn HOAN_THANH, loại bỏ đơn hủy và đơn chưa xong"""
        khoang_ngay = services.phan_tich_khoang_ngay(ky_bao_cao="this_month")
        chi_so_kpi = services.lay_chi_so_tong_quan(khoang_ngay)

        # Doanh thu = tiền hàng của DH001 (80.000đ, không gồm phí ship), không tính DH002 và DH003
        self.assertEqual(chi_so_kpi["revenue"]["value"], 80000)

    def test_m5_br02_dem_don_hang_va_dang_xu_ly(self):
        """M5-BR02: Tổng đơn đặt loại bỏ DA_HUY, đơn đang xử lý gồm các trạng thái vận hành"""
        khoang_ngay = services.phan_tich_khoang_ngay(ky_bao_cao="this_month")
        chi_so_kpi = services.lay_chi_so_tong_quan(khoang_ngay)

        # Đơn đặt: DH001 + DH002 = 2 đơn (DH003 bị hủy không tính)
        self.assertEqual(chi_so_kpi["orders"]["value"], 2)
        # Đơn đang xử lý: DH002 (DANG_CHUAN_BI) = 1 đơn
        self.assertEqual(chi_so_kpi["processing_orders"]["value"], 1)

    def test_m5_br03_san_pham_ban_chay(self):
        """M5-BR03: Top sản phẩm bán chạy chỉ tính trên đơn HOAN_THANH"""
        khoang_ngay = services.phan_tich_khoang_ngay(ky_bao_cao="this_month")
        ds_ban_chay = services.lay_san_pham_ban_chay(khoang_ngay, so_luong_top=5, sap_xep_theo="sl")

        self.assertTrue(len(ds_ban_chay) >= 2)
        # BT01 bán 4 cái, BT02 bán 1 cái -> BT01 phải xếp hạng 1
        self.assertEqual(ds_ban_chay[0]["code"], "BT01")
        self.assertEqual(ds_ban_chay[0]["qty"], 4)
        self.assertEqual(ds_ban_chay[1]["code"], "BT02")
        self.assertEqual(ds_ban_chay[1]["qty"], 1)

    def test_ky_rong_hien_thi_khong_va_ti_le_khong_xac_dinh(self):
        khoang_ngay = services.phan_tich_khoang_ngay(
            ky_bao_cao="custom", tu_ngay_str="2020-01-01", den_ngay_str="2020-01-05"
        )
        chi_so_kpi = services.lay_chi_so_tong_quan(khoang_ngay)
        chuoi_thoi_gian = services.lay_chuoi_doanh_thu_theo_thoi_gian(khoang_ngay)

        self.assertEqual(chi_so_kpi["revenue"]["value"], 0)
        self.assertEqual(chi_so_kpi["orders"]["value"], 0)
        self.assertEqual(chi_so_kpi["avg_order_value"]["formatted"], "—")
        self.assertEqual(chi_so_kpi["conversion_rate"]["formatted"], "—")
        self.assertEqual(chi_so_kpi["revenue"]["pct_change"], None)
        self.assertFalse(any(chuoi_thoi_gian["revenue_millions"]))
        self.assertFalse(any(chuoi_thoi_gian["orders_count"]))

    def test_ma_trang_thai_http_cac_view(self):
        """Kiểm tra view trả về HTTP 200 OK"""
        trinh_duyet = Client()
        trinh_duyet.force_login(self.tai_khoan_quan_ly)
        phan_hoi_tong_quan = trinh_duyet.get("/reports/dashboard/")
        self.assertEqual(phan_hoi_tong_quan.status_code, 200, phan_hoi_tong_quan.get("Location"))
        self.assertEqual(phan_hoi_tong_quan.content.count(b'class="report-kpi"'), 8)
        self.assertContains(phan_hoi_tong_quan, "Bốn chỉ số kinh doanh quan trọng")

        phan_hoi_chi_tiet = trinh_duyet.get("/reports/chi-tiet/?tab=revenue")
        self.assertEqual(phan_hoi_chi_tiet.status_code, 200)
        self.assertContains(phan_hoi_chi_tiet, "Chi tiết đơn hàng")

        phan_hoi_api = trinh_duyet.get("/reports/api/dashboard-data/")
        self.assertEqual(phan_hoi_api.status_code, 200)

    def test_co_cau_doanh_thu_gom_ca_hai_loai_khach_khi_dang_loc(self):
        DonHang.objects.create(
            ma_dh="DH004",
            khach_hang=self.khach_hang,
            loai_khach_hang_ap_dung=self.loai_si,
            ho_ten_nguoi_nhan="Nguyễn Văn A",
            sdt_nguoi_nhan="0901234567",
            dia_chi_giao_hang="123 Hải Phòng, Đà Nẵng",
            tinh_thanh=self.tinh_da_nang,
            tong_tien_hang=Decimal("200000"),
            phi_van_chuyen=Decimal("0"),
            tong_thanh_toan=Decimal("200000"),
            phuong_thuc_thanh_toan=self.pttt,
            trang_thai_thanh_toan=TrangThaiThanhToan.DA_THANH_TOAN,
            trang_thai=TrangThaiDonHang.HOAN_THANH,
            ngay_dat=self.thoi_diem_hien_tai,
            thoi_diem_hoan_thanh=self.thoi_diem_hien_tai,
        )
        trinh_duyet = Client()
        trinh_duyet.force_login(self.tai_khoan_quan_ly)

        tong_quan = trinh_duyet.get(
            "/reports/dashboard/",
            {"customer_type": self.loai_le.ma_loai_kh},
        )
        chi_tiet = trinh_duyet.get(
            "/reports/chi-tiet/",
            {"tab": "revenue", "customer_type": self.loai_le.ma_loai_kh},
        )

        for phan_hoi in (tong_quan, chi_tiet):
            self.assertEqual(phan_hoi.status_code, 200)
            self.assertEqual(
                phan_hoi.context["customer_ratio"]["values"],
                [200000, 80000],
            )
            self.assertEqual(
                phan_hoi.context["customer_ratio"]["percentages"],
                [71.4, 28.6],
            )

    def test_bo_loc_san_pham_va_doanh_thu_ap_dung_cho_bao_cao(self):
        trinh_duyet = Client()
        trinh_duyet.force_login(self.tai_khoan_quan_ly)

        tong_quan = trinh_duyet.get(
            "/reports/dashboard/",
            {"product": "SP01", "amount_min": "50000", "amount_max": "100000"},
        )
        self.assertEqual(tong_quan.status_code, 200)
        self.assertEqual(tong_quan.context["kpis"]["revenue"]["value"], 80000)
        self.assertEqual(tong_quan.context["kpis"]["orders"]["value"], 1)

        chi_tiet = trinh_duyet.get(
            "/reports/chi-tiet/",
            {
                "tab": "revenue",
                "product": "SP01",
                "amount_min": "50000",
                "q": "DH001",
            },
        )
        self.assertEqual(chi_tiet.status_code, 200)
        self.assertEqual(chi_tiet.context["order_details"]["total_records"], 1)
        self.assertEqual(
            chi_tiet.context["order_details"]["items"][0]["line_items"][0]["product_name"],
            self.san_pham.ten_sp,
        )
        self.assertContains(chi_tiet, "q=DH001")
        self.assertNotContains(chi_tiet, "category=None")
        self.assertNotContains(chi_tiet, "product=None")
        self.assertContains(chi_tiet, 'action="/reports/chi-tiet/"')
        self.assertContains(chi_tiet, 'name="amount_min" min="0" step="1"')
        self.assertContains(chi_tiet, "Tổng cộng")
        self.assertContains(chi_tiet, "Sản phẩm bán chạy")
        self.assertContains(chi_tiet, "Áp dụng bộ lọc")
        self.assertNotContains(chi_tiet, "<details class=\"report-extra-filters\">")

        for tab in ("products", "recent", "area"):
            phan_hoi_khong_loc = trinh_duyet.get("/reports/chi-tiet/", {"tab": tab})
            self.assertEqual(phan_hoi_khong_loc.status_code, 200, tab)
            phan_hoi_co_loc = trinh_duyet.get(
                "/reports/chi-tiet/",
                {"tab": tab, "product": "SP01", "pttt": "PT001"},
            )
            self.assertEqual(phan_hoi_co_loc.status_code, 200, tab)

        self.san_pham.trang_thai = "INACTIVE"
        self.san_pham.save(update_fields=["trang_thai"])
        bao_cao_sp_cu = trinh_duyet.get(
            "/reports/chi-tiet/",
            {"tab": "revenue", "product": self.san_pham.ma_sp},
        )
        self.assertEqual(bao_cao_sp_cu.status_code, 200)
        self.assertEqual(bao_cao_sp_cu.context["active_tab"], "revenue")
        self.assertContains(bao_cao_sp_cu, 'name="product"')

        xuat_csv = trinh_duyet.get(
            "/reports/export/csv/",
            {"tab": "products", "product": "SP01", "pttt": "PT001"},
        )
        self.assertEqual(xuat_csv.status_code, 200)
        self.assertIn("text/csv", xuat_csv["Content-Type"])
        nhat_ky_xuat = NhatKyXuatBaoCao.objects.get()
        self.assertEqual(nhat_ky_xuat.nhan_vien_id, "NV001")
        self.assertEqual(nhat_ky_xuat.loai_bao_cao, "Sản phẩm bán chạy")
        self.assertEqual(nhat_ky_xuat.dinh_dang_file, NhatKyXuatBaoCao.DinhDang.CSV)
        self.assertIn('"product": "SP01"', nhat_ky_xuat.bo_loc_ap_dung)

        khong_khop = trinh_duyet.get(
            "/reports/chi-tiet/",
            {"tab": "revenue", "product": "SP01", "amount_min": "100001"},
        )
        self.assertEqual(khong_khop.status_code, 200)
        self.assertEqual(khong_khop.context["order_details"]["total_records"], 0)

        khoang_tien_sai = trinh_duyet.get(
            "/reports/dashboard/",
            {"amount_min": "100000", "amount_max": "50000"},
        )
        self.assertEqual(khoang_tien_sai.status_code, 400)
        self.assertContains(khoang_tien_sai, "Không thể áp dụng bộ lọc", status_code=400)

        sp_khong_ton_tai = trinh_duyet.get(
            "/reports/chi-tiet/",
            {"product": "DOES_NOT_EXIST"},
        )
        self.assertEqual(sp_khong_ton_tai.status_code, 400)
        self.assertContains(sp_khong_ton_tai, "Quay lại báo cáo chi tiết", status_code=400)

        loi_api = trinh_duyet.get(
            "/reports/api/detail-data/",
            {"product": "DOES_NOT_EXIST"},
        )
        self.assertEqual(loi_api.status_code, 400)
        self.assertEqual(loi_api.json()["status"], "error")

        ngay_khong_hop_le = trinh_duyet.get(
            "/reports/chi-tiet/",
            {"preset": "custom", "start_date": "2026-11-06", "end_date": "2026-11-01"},
        )
        self.assertEqual(ngay_khong_hop_le.status_code, 400)
        self.assertContains(ngay_khong_hop_le, "Ngày bắt đầu không được sau ngày kết thúc.", status_code=400)

    # ------------------------------------------------------------------
    # Hàm hỗ trợ kiểm thử
    # ------------------------------------------------------------------
    def _tao_don_hang(
        self,
        ma_dh,
        *,
        khach_hang=None,
        loai=None,
        tong_tien="100000",
        phi_ship="0",
        trang_thai=TrangThaiDonHang.HOAN_THANH,
        sdt="0901234567",
        ten_nguoi_nhan="Nguyễn Văn A",
    ):
        tong_tien = Decimal(tong_tien)
        phi_ship = Decimal(phi_ship)
        da_hoan_thanh = trang_thai == TrangThaiDonHang.HOAN_THANH
        return DonHang.objects.create(
            ma_dh=ma_dh,
            khach_hang=khach_hang or self.khach_hang,
            loai_khach_hang_ap_dung=loai or self.loai_le,
            ho_ten_nguoi_nhan=ten_nguoi_nhan,
            sdt_nguoi_nhan=sdt,
            dia_chi_giao_hang="123 Hải Phòng, Đà Nẵng",
            tinh_thanh=self.tinh_da_nang,
            tong_tien_hang=tong_tien - phi_ship,
            phi_van_chuyen=phi_ship,
            tong_thanh_toan=tong_tien,
            phuong_thuc_thanh_toan=self.pttt,
            trang_thai_thanh_toan=(
                TrangThaiThanhToan.DA_THANH_TOAN
                if da_hoan_thanh
                else TrangThaiThanhToan.CHUA_THANH_TOAN
            ),
            trang_thai=trang_thai,
            ngay_dat=self.thoi_diem_hien_tai,
            thoi_diem_hoan_thanh=self.thoi_diem_hien_tai if da_hoan_thanh else None,
        )

    def _them_dong_chi_tiet(self, ma_ctdh, don_hang, bien_the, so_luong, don_gia):
        don_gia = Decimal(don_gia)
        return ChiTietDonHang.objects.create(
            ma_ctdh=ma_ctdh,
            don_hang=don_hang,
            bien_the=bien_the,
            so_luong=so_luong,
            don_gia=don_gia,
            thanh_tien=don_gia * so_luong,
            loai_gia_ap_dung="GIA_LE",
        )

    def _khoang_ngay_tuy_chon(self, tu_ngay, den_ngay):
        return services.phan_tich_khoang_ngay(
            ky_bao_cao="custom", tu_ngay_str=tu_ngay, den_ngay_str=den_ngay
        )

    def _doc_cac_dong_csv(self, phan_hoi):
        noi_dung = phan_hoi.content.decode("utf-8-sig")
        return list(csv.reader(io.StringIO(noi_dung)))

    # ------------------------------------------------------------------
    # Độ chi tiết biểu đồ: hôm nay -> giờ; năm nay -> tháng; các kỳ khác -> ngày
    # ------------------------------------------------------------------
    def test_nhom_thoi_gian_theo_ky_bao_cao(self):
        ham_xac_dinh = services.xac_dinh_nhom_thoi_gian
        self.assertEqual(ham_xac_dinh(services.phan_tich_khoang_ngay("today")), "hour")
        self.assertEqual(ham_xac_dinh(services.phan_tich_khoang_ngay("7days")), "day")
        self.assertEqual(ham_xac_dinh(services.phan_tich_khoang_ngay("this_month")), "day")
        self.assertEqual(ham_xac_dinh(services.phan_tich_khoang_ngay("last_month")), "day")
        self.assertEqual(ham_xac_dinh(services.phan_tich_khoang_ngay("this_quarter")), "day")
        self.assertEqual(ham_xac_dinh(services.phan_tich_khoang_ngay("this_year")), "month")

        self.assertEqual(ham_xac_dinh(self._khoang_ngay_tuy_chon("2025-01-01", "2025-01-05")), "day")
        self.assertEqual(ham_xac_dinh(self._khoang_ngay_tuy_chon("2025-01-01", "2025-01-31")), "day")
        self.assertEqual(ham_xac_dinh(self._khoang_ngay_tuy_chon("2025-01-01", "2025-03-31")), "day")
        self.assertEqual(ham_xac_dinh(self._khoang_ngay_tuy_chon("2024-01-01", "2024-12-31")), "day")
        # Có thể chỉ định rõ độ chi tiết
        self.assertEqual(ham_xac_dinh(services.phan_tich_khoang_ngay("this_year"), "quarter"), "quarter")

    def test_bieu_do_hom_nay_luon_hien_du_24_gio(self):
        chuoi_thoi_gian = services.lay_chuoi_doanh_thu_theo_thoi_gian(services.phan_tich_khoang_ngay("today"))
        self.assertEqual(chuoi_thoi_gian["group_by"], "hour")
        self.assertEqual(chuoi_thoi_gian["labels"], [f"{gio}h" for gio in range(24)])
        self.assertEqual(len(chuoi_thoi_gian["revenue_exact"]), 24)
        self.assertEqual(len(chuoi_thoi_gian["orders_count"]), 24)

    def test_bieu_do_lap_day_du_cac_ky_va_nhan(self):
        theo_ngay = services.lay_chuoi_doanh_thu_theo_thoi_gian(
            self._khoang_ngay_tuy_chon("2025-01-01", "2025-01-03"), nhom_theo="day"
        )
        self.assertEqual(theo_ngay["labels"], ["01/01", "02/01", "03/01"])

        # Tuần ISO bắt đầu Thứ Hai: 30/12/2024 thuộc T01/2025, không bao giờ ra T00
        theo_tuan = services.lay_chuoi_doanh_thu_theo_thoi_gian(
            self._khoang_ngay_tuy_chon("2025-01-01", "2025-01-31"), nhom_theo="week"
        )
        self.assertEqual(
            theo_tuan["labels"],
            ["T01/2025", "T02/2025", "T03/2025", "T04/2025", "T05/2025"],
        )
        self.assertEqual(theo_tuan["revenue_millions"], [0.0] * 5)
        self.assertEqual(theo_tuan["orders_count"], [0] * 5)

        # Nhãn tháng: kỳ vắt qua 2 năm thì kèm năm, cùng năm chỉ ghi "Tháng N"
        self.assertEqual(
            [nhan for _, nhan in services._duyet_cac_ky(date(2024, 11, 15), date(2025, 1, 10), "month")],
            ["Tháng 11/2024", "Tháng 12/2024", "Tháng 1/2025"],
        )
        self.assertEqual(
            [nhan for _, nhan in services._duyet_cac_ky(date(2025, 1, 5), date(2025, 3, 20), "month")],
            ["Tháng 1", "Tháng 2", "Tháng 3"],
        )
        # Tháng không có dữ liệu vẫn hiện đủ (giá trị 0)
        thang_rong = services.lay_chuoi_doanh_thu_theo_thoi_gian(
            self._khoang_ngay_tuy_chon("2025-01-05", "2025-03-20"), nhom_theo="month"
        )
        self.assertEqual(thang_rong["labels"], ["Tháng 1", "Tháng 2", "Tháng 3"])
        self.assertEqual(thang_rong["revenue_exact"], [0, 0, 0])
        self.assertEqual(thang_rong["orders_count"], [0, 0, 0])

        theo_quy = services.lay_chuoi_doanh_thu_theo_thoi_gian(
            self._khoang_ngay_tuy_chon("2025-02-10", "2025-08-20"), nhom_theo="quarter"
        )
        self.assertEqual(theo_quy["labels"], ["Q1/2025", "Q2/2025", "Q3/2025"])
        self.assertEqual(theo_quy["group_by"], "quarter")

    def test_bieu_do_nam_nay_luon_hien_du_12_thang(self):
        hom_nay = timezone.localdate()
        chuoi_thoi_gian = services.lay_chuoi_doanh_thu_theo_thoi_gian(services.phan_tich_khoang_ngay("this_year"))
        self.assertEqual(chuoi_thoi_gian["group_by"], "month")
        self.assertEqual(chuoi_thoi_gian["labels"], [f"Tháng {thang}" for thang in range(1, 13)])
        doanh_thu_ky_vong = [0] * 12
        doanh_thu_ky_vong[hom_nay.month - 1] = 80000
        so_don_ky_vong = [0] * 12
        so_don_ky_vong[hom_nay.month - 1] = 2
        # Chỉ tháng hiện tại có dữ liệu; các tháng khác vẫn hiện với giá trị 0
        self.assertEqual(chuoi_thoi_gian["revenue_exact"], doanh_thu_ky_vong)
        self.assertEqual(chuoi_thoi_gian["orders_count"], so_don_ky_vong)

        # Kỳ tuỳ chọn thì chỉ chạy đến ngày kết thúc
        tuy_chon = services.lay_chuoi_doanh_thu_theo_thoi_gian(
            self._khoang_ngay_tuy_chon(f"{hom_nay.year}-01-01", hom_nay.isoformat()),
            nhom_theo="month",
        )
        self.assertEqual(
            tuy_chon["labels"], [f"Tháng {thang}" for thang in range(1, hom_nay.month + 1)]
        )

    def test_tong_bieu_do_dong_nhat_moi_muc_chi_tiet(self):
        khoang_ngay = services.phan_tich_khoang_ngay("this_month")
        for nhom_theo in ("day", "week", "month", "quarter"):
            chuoi_thoi_gian = services.lay_chuoi_doanh_thu_theo_thoi_gian(khoang_ngay, nhom_theo=nhom_theo)
            self.assertEqual(sum(chuoi_thoi_gian["revenue_exact"]), 80000, nhom_theo)
            self.assertEqual(sum(chuoi_thoi_gian["orders_count"]), 2, nhom_theo)
            self.assertEqual(len(chuoi_thoi_gian["labels"]), len(chuoi_thoi_gian["revenue_exact"]))

    def test_tong_quan_va_chi_tiet_tu_chon_do_chi_tiet_theo_ky(self):
        trinh_duyet = Client()
        trinh_duyet.force_login(self.tai_khoan_quan_ly)

        tong_quan = trinh_duyet.get("/reports/dashboard/")
        self.assertEqual(tong_quan.context["timeline"]["group_by"], "day")
        # Tham số group_by trên URL không được ghi đè quy tắc theo kỳ
        ep_kieu = trinh_duyet.get(
            "/reports/dashboard/", {"preset": "this_year", "group_by": "day"}
        )
        self.assertEqual(ep_kieu.context["timeline"]["group_by"], "month")

        chi_tiet = trinh_duyet.get("/reports/chi-tiet/", {"preset": "7days"})
        self.assertEqual(chi_tiet.context["rev_timeline"]["group_by"], "day")
        theo_nam = trinh_duyet.get("/reports/chi-tiet/", {"preset": "this_year"})
        self.assertEqual(theo_nam.context["rev_timeline"]["group_by"], "month")

    # ------------------------------------------------------------------
    # Dashboard API khớp với trang
    # ------------------------------------------------------------------
    def test_api_tong_quan_khop_san_pham_ban_chay_voi_trang(self):
        # BT02 thêm 1 sản phẩm giá cao: doanh thu cao hơn BT01 nhưng số lượng thấp hơn
        don_hang = self._tao_don_hang("DH005", tong_tien="100000")
        self._them_dong_chi_tiet("CT005", don_hang, self.bien_the_2, 1, "100000")
        trinh_duyet = Client()
        trinh_duyet.force_login(self.tai_khoan_quan_ly)

        trang_html = trinh_duyet.get("/reports/dashboard/")
        phan_hoi_api = trinh_duyet.get("/reports/api/dashboard-data/")
        ma_tren_trang = [sp["code"] for sp in trang_html.context["top_products"]]
        ma_tren_api = [sp["code"] for sp in phan_hoi_api.json()["top_products"]]
        self.assertEqual(ma_tren_api, ma_tren_trang)
        self.assertEqual(ma_tren_api[0], "BT01")  # xếp theo số lượng, không theo doanh thu

    # ------------------------------------------------------------------
    # Ô tìm kiếm áp dụng đồng đều
    # ------------------------------------------------------------------
    def test_tim_kiem_khop_dong_nhat_moi_noi(self):
        khoang_ngay = services.phan_tich_khoang_ngay("this_month")
        # DH004: cùng khách hàng nhưng SĐT người nhận khác
        don_hang_4 = self._tao_don_hang("DH004", tong_tien="200000", loai=self.loai_si, sdt="0999999999")
        self._them_dong_chi_tiet("CT004", don_hang_4, self.bien_the_2, 2, "100000")

        # SĐT của khách hàng (không phải SĐT người nhận) phải khớp ở mọi nơi
        for tu_khoa, so_don_ky_vong in (("0901234567", 2), ("0999999999", 1), ("KH001", 2), ("DH004", 1)):
            chi_tiet = services.lay_chi_tiet_don_hang(khoang_ngay, tu_khoa=tu_khoa)
            ti_trong = services.lay_ti_trong_loai_khach(khoang_ngay, tu_khoa=tu_khoa)
            khu_vuc = services.lay_doanh_thu_theo_khu_vuc(khoang_ngay, tu_khoa=tu_khoa)
            self.assertEqual(chi_tiet["total_records"], so_don_ky_vong, tu_khoa)
            self.assertEqual(sum(kv["order_count"] for kv in khu_vuc), so_don_ky_vong, tu_khoa)
            self.assertEqual(ti_trong["total"], int(sum(
                DonHang.objects.filter(
                    trang_thai=TrangThaiDonHang.HOAN_THANH,
                    ma_dh__in=[dong["order_code"] for dong in chi_tiet["items"]],
                ).values_list("tong_tien_hang", flat=True)
            )), tu_khoa)

        # Các tab sản phẩm bán chạy / bán gần đây cũng phải theo q
        ban_chay = services.lay_san_pham_ban_chay(khoang_ngay, tu_khoa="DH004")
        self.assertEqual([sp["code"] for sp in ban_chay], ["BT02"])
        self.assertEqual(ban_chay[0]["qty"], 2)
        gan_day = services.lay_san_pham_ban_gan_day(khoang_ngay=khoang_ngay, tu_khoa="DH001")
        self.assertTrue(gan_day)
        self.assertEqual({dong["order_code"] for dong in gan_day}, {"DH001"})

    # ------------------------------------------------------------------
    # Nhận diện khách sỉ chỉ theo mã LKH002
    # ------------------------------------------------------------------
    def test_nhan_dien_khach_si_theo_ma_khong_theo_ten(self):
        # "Khách Basic Visa" chứa chuỗi "si" nhưng không phải khách sỉ
        LoaiKhachHang.objects.filter(ma_loai_kh="LKH001").update(
            ten_loai_kh="Khách Basic Visa"
        )
        khoang_ngay = services.phan_tich_khoang_ngay("this_month")
        ti_trong = services.lay_ti_trong_loai_khach(khoang_ngay)
        self.assertEqual(ti_trong["values"], [0, 80000])

        chi_tiet = services.lay_chi_tiet_don_hang(khoang_ngay)
        self.assertEqual(chi_tiet["items"][0]["customer_type"], "Khách lẻ")
        self.assertFalse(chi_tiet["items"][0]["is_si"])

        don_hang_4 = self._tao_don_hang("DH004", tong_tien="200000", loai=self.loai_si)
        self._them_dong_chi_tiet("CT004", don_hang_4, self.bien_the_1, 1, "200000")
        ti_trong = services.lay_ti_trong_loai_khach(khoang_ngay)
        self.assertEqual(ti_trong["values"], [200000, 80000])
        gan_day = services.lay_san_pham_ban_gan_day(khoang_ngay=khoang_ngay, tu_khoa="DH004")
        self.assertEqual(gan_day[0]["customer_type"], "Sỉ")

    # ------------------------------------------------------------------
    # Các tab: sản phẩm bán chạy / bán gần đây / khu vực
    # ------------------------------------------------------------------
    def test_san_pham_ban_chay_tra_ve_so_don_va_gia_trung_binh(self):
        khoang_ngay = services.phan_tich_khoang_ngay("this_month")
        ban_chay = services.lay_san_pham_ban_chay(khoang_ngay, so_luong_top=5)
        self.assertEqual(ban_chay[0]["code"], "BT01")
        self.assertEqual(ban_chay[0]["order_count"], 1)
        self.assertEqual(ban_chay[0]["price_raw"], 15000)  # Giá bán TB = 60.000 / 4
        self.assertEqual(ban_chay[0]["revenue_raw"], 60000)  # Tiền hàng, không gồm phí VC

    def test_san_pham_ban_gan_day_hien_trang_thai_va_bo_don_huy(self):
        self._them_dong_chi_tiet("CT003", self.don_hang_2, self.bien_the_1, 2, "15000")  # đang chuẩn bị
        self._them_dong_chi_tiet("CT004", self.don_hang_3, self.bien_the_1, 1, "15000")  # đã hủy
        khoang_ngay = services.phan_tich_khoang_ngay("this_month")
        cac_dong = services.lay_san_pham_ban_gan_day(gioi_han=None, khoang_ngay=khoang_ngay)

        self.assertEqual({dong["order_code"] for dong in cac_dong}, {"DH001", "DH002"})
        theo_ma_don = {dong["order_code"]: dong for dong in cac_dong}
        self.assertEqual(
            theo_ma_don["DH001"]["order_status_key"], TrangThaiDonHang.HOAN_THANH
        )
        self.assertEqual(
            theo_ma_don["DH002"]["order_status_key"], TrangThaiDonHang.DANG_CHUAN_BI
        )
        self.assertTrue(all(dong["order_status"] for dong in cac_dong))
        # Cột tồn kho đã bỏ vì không có nguồn dữ liệu thật
        self.assertTrue(all("stock_status" not in dong for dong in cac_dong))

    def test_bao_cao_khu_vuc_dem_don_va_khach(self):
        khoang_ngay = services.phan_tich_khoang_ngay("this_month")
        khu_vuc = services.lay_doanh_thu_theo_khu_vuc(khoang_ngay)
        self.assertEqual(len(khu_vuc), 1)
        self.assertEqual(khu_vuc[0]["province"], self.tinh_da_nang.ten_tinh)
        self.assertEqual(khu_vuc[0]["order_count"], 1)
        self.assertEqual(khu_vuc[0]["customer_count"], 1)
        # Doanh thu khu vực là tiền hàng (không gồm phí vận chuyển), khớp KPI doanh thu
        chi_so_kpi = services.lay_chi_so_tong_quan(khoang_ngay)
        self.assertEqual(khu_vuc[0]["revenue"], chi_so_kpi["revenue"]["value"])

        # Khi lọc theo sản phẩm chỉ tính tiền hàng của dòng khớp
        theo_san_pham = services.lay_doanh_thu_theo_khu_vuc(khoang_ngay, ma_sp="SP01")
        self.assertEqual(theo_san_pham[0]["revenue"], 80000)
        self.assertEqual(
            services.co_so_doanh_thu(ma_sp="SP01"), "tien_hang"
        )
        self.assertEqual(services.co_so_doanh_thu(), "tien_hang")

    # ------------------------------------------------------------------
    # Footer bảng chi tiết doanh thu
    # ------------------------------------------------------------------
    def test_chan_bang_chi_tiet_don_khop_cac_dong(self):
        # DH004: tiền hàng 180.000 + ship 20.000 = tổng thanh toán 200.000
        self._tao_don_hang("DH004", tong_tien="200000", phi_ship="20000")
        khoang_ngay = services.phan_tich_khoang_ngay("this_month")
        chi_tiet = services.lay_chi_tiet_don_hang(khoang_ngay)
        cac_don = chi_tiet["items"]
        tom_tat = chi_tiet["summary"]

        self.assertEqual(len(cac_don), 2)
        # "Tổng TT" ở footer phải bằng tổng cột Tổng TT của các dòng
        self.assertEqual(sum(don["total_payment_raw"] for don in cac_don), 300000)
        self.assertEqual(tom_tat["sum_total"], "300.000đ")
        self.assertEqual(sum(don["subtotal_raw"] for don in cac_don), 260000)
        self.assertEqual(tom_tat["sum_subtotal"], "260.000đ")
        self.assertEqual(tom_tat["sum_shipping"], "40.000đ")
        # Doanh thu thuần = tiền hàng, không gồm phí vận chuyển
        self.assertEqual(tom_tat["sum_net_revenue"], "260.000đ")

    def test_loc_khoang_tien_dung_tien_hang(self):
        # DH001: tiền hàng 80.000, tổng thanh toán 100.000 (gồm ship 20.000)
        trinh_duyet = Client()
        trinh_duyet.force_login(self.tai_khoan_quan_ly)
        duoi_nguong = trinh_duyet.get("/reports/dashboard/", {"amount_min": "90000"})
        self.assertEqual(duoi_nguong.status_code, 200)
        self.assertEqual(duoi_nguong.context["kpis"]["revenue"]["value"], 0)
        trong_khoang = trinh_duyet.get(
            "/reports/dashboard/", {"amount_min": "80000", "amount_max": "80000"}
        )
        self.assertEqual(trong_khoang.context["kpis"]["revenue"]["value"], 80000)

    # ------------------------------------------------------------------
    # Xuất CSV
    # ------------------------------------------------------------------
    def test_xuat_csv_doanh_thu_theo_tim_kiem_va_sap_xep(self):
        self._tao_don_hang("DH004", tong_tien="200000")
        trinh_duyet = Client()
        trinh_duyet.force_login(self.tai_khoan_quan_ly)

        tat_ca = self._doc_cac_dong_csv(
            trinh_duyet.get("/reports/export/csv/", {"tab": "revenue", "order_sort": "order_code", "order_sort_dir": "asc"})
        )
        self.assertEqual([dong[0] for dong in tat_ca[1:]], ["DH001", "DH004"])
        giam_dan = self._doc_cac_dong_csv(
            trinh_duyet.get("/reports/export/csv/", {"tab": "revenue", "order_sort": "order_code", "order_sort_dir": "desc"})
        )
        self.assertEqual([dong[0] for dong in giam_dan[1:]], ["DH004", "DH001"])

        phan_hoi_loc = trinh_duyet.get(
            "/reports/export/csv/", {"tab": "revenue", "q": "DH004"}
        )
        self.assertTrue(phan_hoi_loc.content.startswith("\ufeff".encode("utf-8")))
        da_loc = self._doc_cac_dong_csv(phan_hoi_loc)
        self.assertEqual([dong[0] for dong in da_loc[1:]], ["DH004"])

        nhat_ky_cuoi = NhatKyXuatBaoCao.objects.order_by("-ma_nhat_ky_xuat").first()
        self.assertIn('"q": "DH004"', nhat_ky_cuoi.bo_loc_ap_dung)

    def test_xuat_csv_cac_tab_khac_theo_tim_kiem(self):
        trinh_duyet = Client()
        trinh_duyet.force_login(self.tai_khoan_quan_ly)
        for tab, so_cot_tieu_de in (("products", 11), ("recent", 9), ("area", 7)):
            co_ket_qua = self._doc_cac_dong_csv(trinh_duyet.get("/reports/export/csv/", {"tab": tab, "q": "DH001"}))
            khong_ket_qua = self._doc_cac_dong_csv(trinh_duyet.get("/reports/export/csv/", {"tab": tab, "q": "KHONG_TON_TAI"}))
            self.assertEqual(len(co_ket_qua[0]), so_cot_tieu_de, tab)
            self.assertGreater(len(co_ket_qua), 1, tab)
            self.assertEqual(len(khong_ket_qua), 1, tab)  # chỉ còn dòng tiêu đề

    def test_xuat_csv_vo_hieu_hoa_cong_thuc_bang_tinh(self):
        tai_khoan = TaiKhoan.objects.create(
            ma_tk="TK003",
            email="evil@gmail.com",
            vai_tro=TaiKhoan.VaiTro.CUSTOMER,
        )
        khach_nguy_hiem = KhachHang.objects.create(
            ma_kh="KH002",
            tai_khoan=tai_khoan,
            loai_khach_hang=self.loai_le,
            ho_ten="=HYPERLINK(\"http://evil.test\",\"x\")",
            so_dien_thoai="0911111111",
        )
        self._tao_don_hang("DH004", khach_hang=khach_nguy_hiem, tong_tien="200000")
        trinh_duyet = Client()
        trinh_duyet.force_login(self.tai_khoan_quan_ly)

        cac_dong = self._doc_cac_dong_csv(
            trinh_duyet.get("/reports/export/csv/", {"tab": "revenue", "q": "DH004"})
        )
        self.assertEqual(cac_dong[1][2], "'=HYPERLINK(\"http://evil.test\",\"x\")")
        # Số liệu thuần vẫn giữ nguyên, không bị thêm dấu '
        self.assertEqual(cac_dong[1][8], "200000")

    def test_cac_bang_ho_tro_csdl_san_sang(self):
        self.assertEqual(
            set(DonViTinh.objects.values_list("ky_hieu", flat=True)),
            {"goi", "hop", "thung"},
        )
        self.assertEqual(
            NhatKyXuatBaoCao._meta.db_table,
            "NHATKY_XUAT_BAOCAO",
        )
