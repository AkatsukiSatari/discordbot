# Wingsbeat • Bot Discord cho server

Bot Python chạy trên Windows, hỗ trợ quản lý quyền, bình chọn, chào thành viên, phát nhạc, thị trường mô phỏng và bộ sưu tập fruit.

## Bộ sưu tập fruit

Mỗi người có **5 lượt mở Common Chest** trong từng server (riêng tài khoản đặc biệt có lượt mở không giới hạn), mỗi lượt tốn **50.000 token** trừ trực tiếp từ ví `/market` (cần mở `/market menu` trước để tạo ví). Lượt thứ 5 bắt đầu thời gian chờ 24 giờ. Hết thời gian chờ, cả 5 lượt được cấp lại cùng lúc. Nếu trong 10 lần quay gần nhất có trái F xuất hiện lặp lại, trọng số của nhóm tier chứa trái F sẽ được tăng lên. Lệnh và nút mở dùng chung lượt. Bot lưu lịch sử qua các lần khởi động lại. Kho riêng theo người chơi và server. Giá trị mỗi trái được hiển thị bằng token để so sánh khi trao đổi và xếp hạng. Khoản chi mở Common Chest được tách riêng khỏi chỉ số lãi/lỗ đầu tư cổ phiếu trên `/market profile`. Bot đã gỡ chợ fruit.

| Lệnh | Cách dùng |
| --- | --- |
| `/bloxfruit gacha` | Mở Common Chest (50.000 token), xem tỷ lệ tier và tỷ lệ từng trái trong 44 loại. |
| `/random common` | Trả 50.000 token từ ví Market để nhận một trái ngẫu nhiên. Bot lưu vào kho trước khi hiển thị GIF 5 giây và kết quả. |
| `/storage fruit` | Xem số lượng, tier, giá trị token mỗi trái và số đang chờ đổi. |
| `/upgrade fruit` hoặc `/upgarde fruit` | Chọn 8 trái cùng tier, xem tỷ lệ ở bậc kế tiếp rồi xác nhận để nhận một trái ngẫu nhiên ở bậc đó. |
| `/trade` | Đề nghị đổi trái trong cùng server. Mỗi bên tối đa 5 loại, ví dụ `Rocket*3` đổi `Spin*2`. Tổng giá trị bên cao hơn tối đa bằng 150% bên thấp hơn. |
| `/show mytop` | Chia sẻ 5 loại có giá trị cao nhất trong kênh hiện tại. Nút **Top 5** trong menu cho xem riêng. |

**Tỷ lệ Common Chest** theo bảng phân loại là Common 55%, Uncommon 25%, Epic 12%, Legendary 6,5% và Mythical 1,5%. Sau khi chọn tier, bot chọn một trái theo trọng số `weight` chia cho tổng trọng số trong tier đó. Ví dụ Magnet và Spirit đều có trọng số 1 trong Mythical. Eagle dùng trọng số 10 của Falcon. Tỷ lệ từng trái trên bảng Common Chest đã nhân với tỷ lệ tier.

**Nâng cấp** theo thứ tự Common → Uncommon → Epic → Legendary → Mythical. Bot chỉ chọn trong tier kế tiếp và dùng cùng trọng số từng trái. Mythical là bậc cuối. Menu gợi ý 8 trái khả dụng có giá trị thấp nhất. Bạn có thể sửa nguyên liệu, ví dụ `Rocket*5, Spin*3`. Sau khi xác nhận, bạn không thể hoàn tác. Cả hai cách viết lệnh dùng chung quyền `/upgrade`.

**Trao đổi** giữ riêng các trái trong đề nghị cho đến khi có người nhận, chủ tin gỡ hoặc hết 24 giờ. Bot kiểm tra lại kho khi xác nhận. Mỗi tin chỉ có một người nhận. Khi cập nhật từ bản cũ, bot tự đóng tin bán và giải phóng các trái đó, giữ nguyên đề nghị trao đổi.

Sao lưu `wingsbeat.sqlite3` khi chuyển máy để giữ kho, đề nghị và lịch sử. Giữ nguyên tên trong `fruit_catalog.json` vì tên là định danh trong kho. `score` là giá trị token nguyên dương, `weight` là trọng số dương có tối đa hai chữ số thập phân.

Ảnh nằm trên máy chạy bot trong thư mục `fruit_assets/` và được loại khỏi Git. Thêm ảnh WebP theo tên trong danh mục, ví dụ `Rocket.webp`, `Dragon East.webp`, cùng `Common Chest.webp`. Khởi động lại bot sau khi thay ảnh hoặc trọng số. Cấp **Attach Files** và **Embed Links** để thấy các bảng có màu. Khi thiếu ảnh, bot dùng chữ cái đầu làm biểu tượng.

## Chơi /market

Gõ `/market help` để xem danh sách lệnh và hướng dẫn chơi riêng tư. Nhấn **Mở game** trong hướng dẫn hoặc gõ `/market menu` để mở bảng cá nhân. Khi đang chơi, bấm **Trợ giúp** để xem lại hướng dẫn mà không đóng bảng.

Mỗi người bắt đầu với **100.000 token mô phỏng** trên từng server. Mục tiêu là theo dõi hoạt động doanh nghiệp và tăng tổng tài sản qua nhiều quý. Token chỉ dùng trong game, không nạp, rút hay quy đổi.

- `/market pay nguoi_nhan:@Minh so_tien:5000` chuyển 5.000 token sau khi bạn xác nhận. Nếu chỉ chọn người nhận, bot sẽ mở ô nhập số token. Cả hai cần mở `/market menu` ít nhất một lần trong cùng server. Nút xác nhận có hiệu lực 2 phút. Nếu số dư thay đổi, hãy tạo lệnh mới.
- `/market profile` chỉ hiển thị cho bạn. Sau khi tham gia bằng `/market menu`, bạn có thể xem thứ hạng, số dư, tổng tài sản, lãi lỗ đầu tư và số lượng cùng giá trị cổ phiếu của từng công ty trong server. Mã chưa sở hữu vẫn hiện 0 cổ phiếu.
- `/market top` mở riêng bảng xếp hạng tổng tài sản trong server. Bạn thấy 10 người đứng đầu và vị trí của mình. Những người có tài sản bằng nhau cùng hạng. Xem bảng không tạo tài khoản.

1. **Bảng giá** hiển thị tin kinh tế, giá từng mã, thay đổi từ quý trước và biểu đồ nến Nhật 12 quý từ trái sang phải. Mỗi mã có thang giá riêng.
2. Chọn công ty để xem **Báo cáo**. Bốn mã hư cấu gồm KITSUNE (điện toán), DRAGON (điện gió), VENOM (thực phẩm) và CONTROL (vận tải). Chọn một quý bên dưới biểu đồ để xem bốn mức giá của quý đó.
3. Nhấn **Mua** hoặc **Bán**, nhập số cổ phiếu nguyên rồi xem lại giá, số dư và số cổ phiếu trước và sau giao dịch. Chỉ nút **Xác nhận** mới thực hiện giao dịch. Hãy xác nhận trước khi sang phút mới. Nếu đổi quý hoặc danh mục thay đổi, hãy đặt lại lệnh.
4. **Danh mục** hiển thị số cổ phiếu, giá vốn trung bình và lãi lỗ đầu tư đã loại trừ token chuyển và nhận. **Giao dịch** hiển thị 10 lần mua bán và 10 lần chuyển hoặc nhận token mới nhất. **Xếp hạng** tính tổng tài sản bằng token còn lại cộng giá trị cổ phiếu. Thành viên khác xem được tên và tổng tài sản trên bảng xếp hạng.
5. Nhấn **Cập nhật** để xem giá mới. Sau 10 phút không thao tác, gõ lại `/market menu`. Đóng menu hoặc khởi động lại bot không xóa danh mục.

### Đọc biểu đồ nến

Nến xanh lục biểu thị giá tăng, đỏ là giảm, vàng là đi ngang. Thân nến nối giá mở (giá đóng quý trước) và giá đóng (giá giao dịch của quý). Mỗi quý chỉ có một giá giao dịch. Râu nến cao và thấp được mô phỏng theo biến động của bốn yếu tố kinh tế và độ nhạy từng ngành. Các mức này chỉ dùng để minh họa, không phải giá giao dịch trong quý.

Trong **Báo cáo**, cột được tô nền ứng với dòng **Mở / Cao / Thấp / Đóng**. Giá đầu biểu đồ và đường nét đứt luôn chỉ giá hiện tại. Xem nến cũ không thay đổi giá mua bán. Bấm **Cập nhật** để quay về nến mới nhất.

[Xem mẫu bảng giá](docs/market-board.png) · [Xem mẫu báo cáo](docs/market-candles.png)

Bot vẽ PNG bằng Pillow trên máy và cần quyền **Attach Files** trong kênh. Khi không có quyền này, giá vẫn hiện bằng chữ. Trên Windows dùng font Segoe UI hoặc Arial, trên Linux cài DejaVu Sans.

### Thời gian và cách tính giá

Mỗi quý kéo dài 1 phút, bắt đầu vào giây 00 theo giờ Việt Nam. Bốn phút thực tương ứng một năm trong game. Bot tính giá theo đồng hồ khi bạn mở hoặc cập nhật bảng, kể cả khi máy từng tắt. Không cần online liên tục để giữ cổ phiếu.

Mô hình dùng chu kỳ 16 bản tin hư cấu cùng chu kỳ năng suất riêng của từng ngành. Sức mua, năng lượng, tín dụng và nhu cầu công nghệ tác động tới lợi nhuận mỗi cổ phiếu. Giá bằng lợi nhuận mỗi cổ phiếu nhân hệ số ngành và làm tròn đến số token nguyên gần nhất. Giá không phụ thuộc vào lựa chọn của người chơi. Đây là mô phỏng giáo dục đơn giản, không dùng dữ liệu giao dịch thật.

Chỉ số chung là trung bình phần trăm biến động của bốn mã trong quý. UP là tăng, DOWN là giảm, CRISIS là giảm từ 10% trở lên. Giá không đổi được ghi là đi ngang. Không có giao dịch tự động khi chuyển quý. Bạn chỉ được bán cổ phiếu đang giữ và mua trong phạm vi số dư.

Quản trị viên mở `/quyen` và chọn `/market` để quản lý quyền chơi. SQLite lưu các bảng `market_accounts`, `market_positions`, `market_trades` và `market_transfers` trong `wingsbeat.sqlite3`. Sao lưu tệp này khi bot tắt nếu chuyển máy.

## Chạy lần đầu

1. Tạo ứng dụng ở [Discord Developer Portal](https://discord.com/developers/applications). Trong **Bot**, bật **Server Members Intent** và lưu thay đổi. Lấy token của bot. Chỉ lưu token trên máy của bạn.
2. Trong **Installation**, bật **Guild Install**. Chọn hai scope `bot` và `applications.commands`. Cấp **View Channels**, **Send Messages**, **Connect**, **Speak**. Dùng **Install Link** để thêm bot vào server bạn quản lý. Xem [hướng dẫn của Discord](https://docs.discord.com/developers/quick-start/getting-started).
3. Giữ token riêng trên máy. Nếu đã chia sẻ token, vào **Bot → Reset Token** để lấy token mới. Không gửi qua chat.
4. Tùy chọn, điền `WELCOME_CHANNEL_ID` bằng ID kênh chào. Nếu để trống, bot dùng kênh hệ thống của mỗi server. Server cần có kênh hệ thống hoặc kênh chào đã cấu hình và bot cần có quyền gửi tin tại đó.
5. Nhấp đúp **start.bat**. Nếu thiếu token hoặc Discord từ chối đăng nhập, dán token vào cửa sổ **Discord Music Bot — Đăng nhập** bằng **Ctrl+V** rồi chọn **Đăng nhập**. Các ký tự được che bằng dấu chấm. Sau khi Discord xác thực, bot lưu token dạng văn bản trong `.env` để dùng cho các lần sau. Đừng chia sẻ tệp này. Đợi dòng “Bot … đang hoạt động”, giữ cửa sổ dòng lệnh mở. Dùng **Ctrl+C** để tắt bot. Chạy lại sau khi sửa cấu hình.

Để sao chép ID, bật **Developer Mode** trong **User Settings → Advanced** trên Discord rồi nhấp chuột phải vào kênh hoặc server và chọn **Copy ID**. Điền `TEST_GUILD_ID` nếu chỉ muốn đồng bộ các lệnh với một server thử nghiệm. Khi bỏ trống, bot đăng ký lệnh nhạc toàn cục và đăng ký riêng `/poll`, `/endpoll` ở từng server khi kết nối hoặc được mời vào. Nếu token bị lộ, hãy đặt lại token trong Developer Portal rồi cập nhật bản trên máy.

## Phân quyền theo người hoặc vai trò

Quản trị viên có quyền **Administrator** gõ `/quyen` rồi nhấn Enter để mở menu riêng. Không cần nhập tham số.

1. Chọn một trong các lệnh `/poll`, `/endpoll`, `/market`, `/play`, `/queue`, `/loop`, `/stop`, `/upload`, `/bloxfruit`, `/random`, `/storage`, `/trade`, `/show`, `/upgrade`. Menu hiển thị quyền hiện tại. Dùng **Trước** và **Sau** nếu danh sách dài.
2. Trong ô **Đối tượng**, chọn tối đa 25 thành viên và vai trò cùng lúc. Ví dụ, chọn cả vai trò Điều hành, An và Bình.
3. Nhấn **Thêm** hoặc **Gỡ** để lưu ngay. Có thể lặp lại nhiều lượt. Mục trùng không được thêm hai lần. Đổi lệnh sẽ bỏ phần đang chọn chưa lưu.
4. Để khôi phục mặc định, nhấn **Đặt lại** rồi **Xác nhận đặt lại**. Nhấn **Đóng** khi xong. Menu hết hạn sau 5 phút không thao tác.

Thêm đối tượng đầu tiên sẽ giới hạn lệnh cho danh sách đã chọn, kể cả khi người gọi là quản trị viên. Chỉ cần khớp một vai trò hoặc được thêm trực tiếp. Gỡ mục cuối cùng sẽ khóa lệnh đến khi thêm lại hoặc đặt lại. Lặp lại cho `/endpoll` nếu muốn cùng nhóm có quyền chốt. Quản trị viên luôn quản lý được danh sách bằng `/quyen`.

Mặc định, `/endpoll` yêu cầu **Manage Messages** ở cả kênh điều khiển và kênh bình chọn. `/upload` yêu cầu **Manage Server**. Các lệnh khác giữ quyền thông thường. Wingsbeat kiểm tra khi chạy lệnh nên người bị chặn có thể vẫn thấy tên lệnh. Quyền do Discord giới hạn trong Integrations hoặc từng kênh vẫn có hiệu lực.

## Bình chọn từ kênh điều khiển

Ví dụ, trong `#dieu-khien`, chạy

```text
/poll cau_hoi:Cuối tuần chơi hôm nào? lua_chon:Thứ bảy | Chủ nhật kenh:#binh-chon kenh_ket_qua:#ket-qua
/endpoll binh_chon:Cuối tuần chơi hôm nào?
```

Chọn câu hỏi từ gợi ý của Discord khi chốt. Bot chỉ gửi xác nhận riêng cho bạn. `kenh` mặc định là kênh đang gõ lệnh. Nếu chọn `kenh_ket_qua`, bot sẽ gửi thêm bảng đếm phiếu vào kênh đó khi chốt sớm hoặc hết giờ. Discord vẫn giữ kết quả ở tin nhắn gốc. Bỏ trống `kenh_ket_qua` ở cả hai lệnh để chỉ dùng kết quả gốc.

Người ra lệnh và bot cần quyền xem và gửi tin nhắn ở kênh đích, quyền tạo bình chọn ở kênh đăng và quyền đọc lịch sử để xem hoặc chốt. Khi chọn nơi tổng kết, lưu ý mọi người ở kênh đó sẽ thấy câu hỏi, đáp án và số phiếu kể cả khi không xem được kênh gốc.

Bot lưu ID, luật phân quyền và câu hỏi đang mở trong `wingsbeat.sqlite3` theo từng server. Bot kiểm tra kết quả đến hạn mỗi 30 giây khi online và xử lý các mục còn chờ sau khi khởi động lại. Việc công bố phụ thuộc vào quyền truy cập lúc gửi và tin nhắn gốc còn tồn tại.

## Tạo bình chọn

Gõ `/poll` trong kênh chat. Nhập `cau_hoi` là “Cuối tuần chơi hôm nào?” và `lua_chon` là `Thứ bảy | Chủ nhật`. Mỗi bình chọn có 2–10 đáp án khác nhau, tối đa 55 ký tự mỗi đáp án. Dùng `so_gio` để đặt thời hạn từ 1 đến 768 giờ (mặc định 24) và `chon_nhieu` để cho phép chọn nhiều đáp án (mặc định tắt).

Người tạo và bot đều cần quyền gửi tin nhắn và tạo bình chọn trong kênh. Discord hiển thị bình chọn công khai, đếm phiếu và tự kết thúc kể cả khi bot tắt. Chỉ người dùng lệnh thấy thông báo lỗi hoặc xác nhận.

## Kết thúc bình chọn sớm

Gõ `/endpoll` từ kênh điều khiển. Tại ô `binh_chon`, chọn câu hỏi rồi nhấn Enter để đóng ngay. Gợi ý tối đa 25 câu hỏi đang mở bạn được xem trong server. Tùy chọn `kenh` lọc theo kênh chứa bình chọn. Tùy chọn `kenh_ket_qua` thay thế kênh tổng kết đã đặt khi tạo.

Nếu không thấy câu hỏi, nhấp chuột phải vào tin nhắn gốc, chọn **Copy Message Link** rồi dán vào ô `binh_chon`. Bot cũng nhận ID tin nhắn. Kết quả vẫn nằm trong tin nhắn gốc và bot gửi riêng đường dẫn cho người dùng lệnh.

Với bình chọn cũ chưa được lưu, dán liên kết hoặc chỉ định `kenh` và ID. Wingsbeat chỉ đóng được bình chọn do chính bot đăng ở cùng server.

## Thử trong một phòng thoại thường

| Lệnh | Bot sẽ làm gì |
| --- | --- |
| `/upload tep:<tệp âm thanh> ten_bai_hat:Tên bài nghe_si:Nghệ sĩ` | Thêm bản thu vào thư viện server. Chỉ người tải lên thấy xác nhận. |
| `/play ten_bai_hat:Attic Secrets` | Bot vào phòng voice của bạn trước khi tìm bài. Nếu không tìm thấy, bot tiếp tục bài đang phát hoặc ở lại chờ bạn thử lại. Khi phát bài mới, bot tắt lặp và giữ hàng chờ. |
| `/queue ten_bai_hat:Aria` | Thêm vào cuối danh sách. Nếu chưa phát, bot bắt đầu ngay. |
| `/queue` | Xem bài hiện tại, trạng thái lặp và hàng chờ. |
| `/loop` | Bật lặp bài đang phát. Gọi lại để tắt, bot chuyển bài khi bài hiện tại kết thúc. |
| `/stop` | Dừng nhạc, hủy yêu cầu đang xử lý, xóa hàng chờ và tắt lặp. Bot vẫn ở lại phòng thoại. |

Trong `/play` và `/queue`, nhập tên hoặc dán link video YouTube, YouTube Music, youtu.be hoặc link bài hát open.spotify.com/track vào ô `ten_bai_hat`. Ô `nguon` dùng khi tìm theo tên.

- **Tự động** ưu tiên thư viện server, sau đó tìm bản CC0 và cuối cùng tra cứu trên các dịch vụ đã cấu hình. Nếu không có kết quả chính xác, bot có thể gợi ý tên gần giống.
- **Thư viện server** chỉ tìm trong các bản thu của server hiện tại. Dùng tên bài để tìm khi dịch vụ bên ngoài mất kết nối.
- **Trực tuyến • CC0** tìm bản có thể phát ngay từ ba bộ nhạc công cộng, kể cả khi server chưa có tệp. Thử `/play ten_bai_hat:Attic Secrets nguon:Trực tuyến • CC0` hoặc `/queue ten_bai_hat:BWV 846 nguon:Trực tuyến • CC0`.
- **YouTube** hoặc **Spotify** tìm thông tin theo tên trên dịch vụ đã chọn, sau đó đối chiếu với các bản có thể phát. Nếu không khớp, bot hiển thị tối đa 5 kết quả tham khảo và giữ nguyên bài đang phát.

Khi dán link đã gắn với đúng một tệp của server, bot dùng ngay tệp đó mà không cần gọi API tra cứu. Với link chưa gắn, kết quả gần đúng hoặc bài trùng tên, người gọi có 25 giây để xác nhận một trong tối đa 5 bản. Bản thu cùng tên có thể khác bản gốc. Các yêu cầu được xử lý theo thứ tự trong mỗi server.

Nếu bot chỉ tìm thấy thông tin, người gọi có quyền `/upload` có thể chọn kết quả trong menu ngay dưới thẻ tra cứu. Chọn tệp bạn có quyền chia sẻ, kiểm tra tên bài và nghệ sĩ rồi gửi. Bấm **Phát ngay** hoặc **Thêm vào hàng chờ** trong vòng 5 phút. Hai nút kiểm tra quyền `/play` và `/queue` tương ứng. Bot lưu liên kết với bản thu cho server hiện tại, kể cả sau khi khởi động lại.

### Menu đang phát

[Xem minh họa menu /play với bìa mặc định](docs/music-menu.png) · Biểu tượng và kích thước thực tế tùy giao diện Discord.

Bảng hiển thị số thứ tự trong phiên, người yêu cầu, ảnh bìa lớn, tên bài, nghệ sĩ và thời lượng nếu có. Bot ưu tiên ảnh bìa của bản thu, sau đó dùng ảnh từ liên kết tra cứu hoặc [bìa Wingsbeat](music/wingsbeat.jpg). Cấp **Attach Files** cho bot để hiển thị bìa trên máy và **Embed Links** để xem bảng chi tiết. Khi các nút hết hạn sau 70 phút, dùng `/queue` để mở lại.

| Nút | Chức năng |
| --- | --- |
| 🔀 | Trộn phần đang chờ khi có ít nhất hai bài. Bài đang phát tiếp tục bình thường. |
| ⏮️ | Quay lại bài trước và giữ bài hiện tại ở đầu hàng chờ. Tắt khi chưa có lịch sử hoặc hàng chờ đầy. |
| ⏸️ / ▶️ | Tạm dừng hoặc phát tiếp. |
| ⏭️ | Bỏ qua bài hiện tại, tắt lặp và phát bài kế tiếp nếu có. |
| 📋 | Xem riêng danh sách chờ, mỗi trang 10 bài. |
| **Player options** | Bật/tắt lặp, phát lại từ đầu, xem chi tiết hoặc dừng như `/stop`. |
| **Playlists** | Chọn một bài từ lịch sử phiên (tối đa 50 bài), thư viện server, FreePD hoặc Open Goldberg để thêm vào hàng chờ. |
| **Browse** | Tìm bài theo tên hoặc liên kết để thêm vào hàng chờ. |
| **Player** | Mở liên kết tra cứu hoặc trang nguồn. Với bài nội bộ không có liên kết, mở bảng chi tiết. |
| ⚙️ | Ẩn/hiện bìa hoặc tên bài kế tiếp trên bảng chung trong phiên. |

Trộn, xem và thêm bài dùng quyền `/queue`. Điều khiển phát, phát lại và cài đặt dùng quyền `/play`. Lặp và dừng dùng quyền `/loop` và `/stop`.

Bot ở lại phòng kể cả khi hết nhạc hoặc sau `/stop`. Khi người cuối cùng rời phòng, bot bắt đầu đếm **5 phút**. Nếu có người quay lại, bot hủy bộ đếm. Lần sau phòng trống, bot đếm lại từ đầu. Các bot khác không được tính là người nghe.

Người dùng ở phòng khác chỉ có thể xem hàng chờ. Hàng chờ tối đa 100 bài, lưu riêng cho mỗi server trong RAM và mất khi bot khởi động lại.

## Thư viện riêng của server

1. Người có quyền **Quản lý máy chủ** hoặc được cấp quyền qua `/quyen` chọn `/upload`. Chỉ thêm tệp bạn có quyền chia sẻ và phát trong server. Mọi người có quyền dùng lệnh nhạc trong server có thể chọn bản thu.
2. Đính kèm MP3, WAV, FLAC, OGG hoặc Opus, tối đa 64 MiB và 65 phút. Discord có thể áp dụng hạn mức thấp hơn. Nếu không nhập `ten_bai_hat`, bot lấy tên tệp bỏ phần mở rộng. Có thể gắn link YouTube hoặc Spotify bằng `lien_ket`, nhập thêm `nghe_si`, `album` và đính kèm `anh_bia` (JPG, PNG hoặc WebP tối đa 5 MiB và 16 triệu điểm ảnh). Bìa được lưu cùng bản thu, tính vào hạn mức của server.
3. Vào phòng voice, dùng `/play` hoặc `/queue` và chọn bài trong gợi ý. Có thể gõ cả tên bài kèm nghệ sĩ. Không cần khóa API cho thư viện riêng.

Bot kiểm tra và chuyển tệp thành Opus bằng FFmpeg. Mỗi server chứa tối đa 500 bản và 1 GiB sau chuyển đổi. Bot từ chối tệp trùng nội dung. Khi chuyển máy, tắt bot rồi sao lưu cả thư mục `music_library/` và tệp `wingsbeat.sqlite3` (bảng `music_uploads`). Hai đường dẫn này được loại khỏi Git.

## Nguồn nhạc và giới hạn

Bot đọc danh mục [FreePD](https://github.com/0lhi/FreePD/tree/cf011c7016595833b550a88ff127f089188b25f8) và [Open Goldberg Variations](https://archive.org/details/OpenGoldbergVariations) từ Internet, giữ tên và liên kết trong bộ nhớ đến khi tắt. Chỉ khi đến lượt, FFmpeg mới mở luồng HTTPS và chuyển thành Opus.

Bot cũng tra trực tiếp 48 trang bản thu của [Open Well-Tempered Clavier](https://commons.wikimedia.org/wiki/Category:Audio_files_of_Open_Well-Tempered_Clavier,_Book_1) trên Wikimedia Commons và chỉ nhận tệp Ogg có nhãn CC0 từ các trang đã chọn. Nếu danh mục này không tải được, [Openverse](https://api.openverse.org/v1/) dự phòng cho một số từ khóa như Bach, Prelude, Fugue hoặc BWV. Các nguồn có thể giới hạn lượt truy cập tạm thời.

Âm thanh đến từ thư viện server và các bộ CC0 nêu trên. Link YouTube và Spotify chỉ dùng để tra cứu thông tin công khai, có hỗ trợ oEmbed khi thiếu khóa. Không hỗ trợ playlist. Gợi ý khi gõ lấy từ thư viện server và các danh mục đã lưu trong bộ nhớ, tránh gửi từng ký tự ra ngoài.

Tùy chọn trong `.env` trên máy chạy bot, khởi động lại sau khi đổi cấu hình:

- `YOUTUBE_API_KEY` bật [tìm kiếm YouTube](https://developers.google.com/youtube/v3/docs/search/list) và [thời lượng video](https://developers.google.com/youtube/v3/docs/videos/list). Có sử dụng hạn mức API.
- `SPOTIFY_CLIENT_ID` và `SPOTIFY_CLIENT_SECRET` bật [tìm kiếm Spotify](https://developer.spotify.com/documentation/web-api/reference/search) và [thông tin bản thu](https://developer.spotify.com/documentation/web-api/reference/get-track) gồm nghệ sĩ, album, thời lượng và ảnh. Bot dùng [Client Credentials](https://developer.spotify.com/documentation/web-api/tutorials/client-credentials-flow). Không đưa các khóa này vào Git hay gửi trong chat.

## Kiểm tra lỗi

- **Không thấy lệnh** — Kiểm tra bot đã được thêm vào server, `applications.commands`, quyền **Use Application Commands** của người gọi và giá trị `TEST_GUILD_ID`. Thử mở lại Discord sau khi đồng bộ.
- **Không thấy /poll** — Gõ `/poll` trong kênh văn bản của server, chọn lệnh có tên Wingsbeat. Nếu dùng Discord trên máy tính, nhấn Ctrl+R để tải lại. Kiểm tra quyền **Use Application Commands** của bạn trong kênh và quyền lệnh trong **Server Settings → Integrations → Wingsbeat**.
- **Không có lời chào** — Nếu Discord chưa cấp quyền nhận sự kiện thành viên, bot vẫn chạy nhạc và bình chọn. Bật **Server Members Intent** trong mục Bot, lưu và khởi động lại bot. Kiểm tra kênh hệ thống hoặc ID kênh chào và quyền xem, gửi tin nhắn. Bot bỏ qua tài khoản bot khác.
- **Không nghe thấy nhạc** — Thử `Attic Secrets` trong phòng thoại thường. Kiểm tra bot có quyền nói, chưa bị tắt tiếng ở server và máy chạy bot có Internet. Nếu một luồng lỗi, bot thử lại một lần rồi bỏ qua.
- **Chưa có môi trường Python** — Cài Python 3.13 bản 64 bit, thêm Python vào PATH và chạy `start.bat`. Tệp này tự tạo `.venv` và cài thư viện nếu thiếu. FFmpeg đi kèm gói `imageio-ffmpeg` trên Windows x64.

## Lệnh PowerShell cho lập trình viên

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe main.py
```

Kiểm thử tự động dùng kết nối Discord giả lập. Kiểm tra cuối trên server thật bằng cách cho một người mới tham gia, phát một bài, thêm bài tiếp theo, bật rồi tắt lặp và quan sát chuyển bài trước khi dùng `/stop`.
