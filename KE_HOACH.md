# Kế hoạch xây dựng bot Discord bằng Python

## Bộ sưu tập fruit

1. Gỡ chợ fruit, đóng tin bán cũ và giữ đề nghị đổi trái. Tách bộ sưu tập khỏi ví Market.
2. Mở Common Chest miễn phí theo tỷ lệ tier trong Excel và trọng số của từng trái trong TXT. Lưu kết quả trước khi hiển thị GIF 5 giây. Sau lượt mở thứ 3, đợi đủ 24 giờ để nhận lại cả 3 lượt.
3. Ghép 8 trái cùng tier thành 1 trái ngẫu nhiên ở tier kế tiếp. Hiển thị tỷ lệ trước khi ghép, loại các trái đang chờ đổi.
4. Kiểm tra đủ 44 loại, từng ranh giới trọng số, khởi động lại, thao tác trùng, hết hạn, đổi quyền và tự hoàn tác nếu ghi kho thất bại.

## Game mô phỏng danh mục đầu tư /market

1. Dựng nền kinh tế hư cấu gồm bốn công ty. Mỗi quý game kéo dài 1 phút thực. Mô hình tính lợi nhuận từ sức mua, tín dụng, chi phí năng lượng và nhu cầu công nghệ. Bản tin giải thích biến động, biểu đồ hiển thị 12 quý và chỉ số thị trường phân biệt tăng, giảm, đi ngang, khủng hoảng.
2. Mỗi thành viên có danh mục riêng trên từng server với 100.000 token vốn mô phỏng. Mua cổ phiếu bằng vốn có sẵn, bán tối đa phần đang sở hữu. Token chỉ dùng trong mô phỏng và có thể chuyển giữa người chơi cùng server. SQLite lưu số dư, số cổ phiếu, giá vốn và nhật ký.
3. Dùng menu riêng của Discord để xem bảng giá, chọn công ty, đọc báo cáo, xem lại giao dịch và so sánh tổng tài sản. Cho người chơi kiểm tra giá và tổng giá trị trước khi xác nhận. Áp dụng quyền /market cả trên menu và khi xác nhận.
4. Kiểm thử qua nhiều quý, đổi quý khi đang thao tác, nhấn xác nhận hai lần, thiếu vốn, bán vượt sở hữu, đổi quyền, cách ly server và khởi động lại. Đồng bộ lệnh với server, giữ nguyên cấu hình các chức năng khác.

## Phân quyền và bình chọn liên kênh

1. Thêm `/quyen` dành cho quản trị viên. Lưu danh sách thành viên và vai trò được dùng từng lệnh theo server trong SQLite. Kiểm tra cả khi gợi ý lẫn khi chạy lệnh.
2. Cho `/poll` chọn kênh đăng và kênh tổng kết. Lưu ID, câu hỏi, hạn chốt và nơi nhận kết quả để xử lý sau khi khởi động lại.
3. Cho `/endpoll` tìm theo câu hỏi, ID hoặc liên kết trong cùng server. Kiểm tra quyền tại kênh đích, chỉ đóng bình chọn của Wingsbeat. Gửi tổng kết sau khi Discord xác nhận số phiếu cuối cùng.
4. Kiểm thử phân quyền, kênh riêng tư, cách ly server, hết hạn tự nhiên và chốt sớm. Đồng bộ lệnh, kiểm tra Discord mà không đăng tin thử lên server thật.

## Bổ sung bình chọn

1. Tạo lệnh `/poll` trong server, nhận câu hỏi, các lựa chọn ngăn bằng dấu |, số giờ và chế độ chọn nhiều.
2. Kiểm tra quyền người gọi và bot, từ chối đáp án trống hoặc trùng, báo lỗi riêng cho người gọi.
3. Đăng bình chọn gốc của Discord để nền tảng quản lý phiếu và thời hạn. Kiểm thử bằng kênh giả lập, đồng bộ lệnh và xác nhận bot online.

> **Tình trạng triển khai** — Đã tích hợp thư viện riêng theo server và ba danh mục CC0. Xem [README.md](README.md) để khởi động và kiểm tra trên Discord thật.

Bot chào thành viên mới bằng tiếng Việt và phát nhạc trong phòng thoại. Chế độ tự động ưu tiên bản thu của server rồi tìm trong các danh mục trực tuyến.

## 1. Hành vi của bot

| Sự kiện hoặc lệnh | Kết quả mong muốn |
| --- | --- |
| Thành viên mới vào server | Gửi “Chào mừng @thành_viên đến với Tên server! 👋” trong kênh đã cấu hình. Bỏ qua tài khoản bot. |
| `/play <ten_bai_hat>` | Tìm bài trực tuyến, vào phòng thoại của người gọi và phát ngay. Hiển thị tên bài, nghệ sĩ nếu có và liên kết nguồn. |
| `/queue <ten_bai_hat>` | Tìm bài trực tuyến, thêm vào cuối hàng chờ và báo vị trí. Nếu chưa phát nhạc thì bắt đầu phát luôn. |
| `/queue` | Hiển thị bài đang phát, trạng thái lặp và danh sách chờ theo thứ tự. |
| `/loop` | Bật hoặc tắt lặp bài hiện tại. Khi tắt, bài phát hết rồi mới chuyển sang bài kế tiếp. Nếu chưa có bài, báo cho người dùng. |
| `/stop` | Dừng ngay, hủy yêu cầu đang xử lý, tắt lặp và xóa hàng chờ. Bot giữ kết nối voice. |

Các quy ước đề xuất cho bản đầu tiên

- Khi đang phát, `/play` chỉ thay bài hiện tại sau khi tìm được bài mới hợp lệ. Tắt lặp và giữ nguyên hàng chờ. Nếu tìm thất bại, bài cũ tiếp tục phát.
- Ai cũng có thể xem hàng chờ. Người điều khiển nhạc phải ở trong phòng thoại của bot. Nếu bot chưa kết nối, người gọi phải ở trong một phòng thoại.
- Mỗi server có một phiên phát độc lập. Bot tự rời phòng và giải phóng phiên sau 5 phút liên tục không có người trong phòng, kể cả khi đang phát nhạc. Các bot khác không được tính là người nghe. Hàng chờ lưu trong RAM nên sẽ mất khi bot khởi động lại.

## 2. Tìm nhạc trực tuyến

1. Xác nhận đã nhận lệnh ngay trên Discord. Chuẩn hóa khoảng trắng và chữ hoa, chữ thường. Giữ nguyên tiếng Việt có dấu, cho phép nhập thêm tên nghệ sĩ.
2. Tải danh mục FreePD, Open Goldberg và Open Well-Tempered Clavier khi có yêu cầu, giữ thông tin bài trong bộ nhớ. Dùng [Openverse Audio API](https://api.openverse.org/v1/) dự phòng cho bộ thứ ba.
3. Đối chiếu thông tin của cả tác phẩm và bản thu với nguồn gốc trước khi phát. Chỉ hỗ trợ nguồn có thể xác minh được. Bỏ qua bản ghi thiếu thông tin hoặc có thông tin mâu thuẫn vì [Openverse không đảm bảo độ chính xác của nhãn giấy phép](https://docs.openverse.org/api/reference/made_with_ov.html).
4. Ưu tiên tên bài và nghệ sĩ khớp nhất. Nếu nhiều bản tương tự, hiển thị tối đa 5 lựa chọn cho người gọi. Khi không có bản phù hợp, báo rõ và giữ nguyên phiên phát.
5. Lưu mã bài và nguồn vào hàng chờ. Khi đến lượt, lấy địa chỉ âm thanh còn hiệu lực từ nguồn đã xác minh. Dùng FFmpeg chuyển luồng âm thanh sang Opus để phát qua Discord. Không lưu tệp nhạc lâu dài.

**Giới hạn về bài hát** — Danh mục phụ thuộc nguồn trực tuyến. Nhiều bài thương mại sẽ không có bản phát phù hợp. Cần thử độ phủ của nguồn ngay ở bước đầu, nhất là với từ khóa tiếng Việt.

## 3. Thứ tự triển khai

| Bước | Công việc | Điều kiện hoàn thành |
| --- | --- | --- |
| 1. Thử nguồn nhạc | Xây dựng `music/search.py` với `aiohttp`. Thử tên chính xác, tên không dấu, tên trùng và từ khóa không có kết quả. | Tìm được ít nhất một bản nhạc đủ thông tin, kiểm tra được nguồn và đọc được luồng bằng FFmpeg. Ghi lại trường hợp không hỗ trợ. |
| 2. Kết nối Discord | Tạo `main.py`, `config.py`, `.env.example`, `.gitignore` và `requirements.txt`. Đăng ký lệnh trên server thử nghiệm trước. | Bot trực tuyến và Discord hiển thị đủ bốn lệnh. |
| 3. Chào thành viên | Trong `cogs/welcome.py`, xử lý `on_member_join`, kiểm tra kênh và quyền gửi tin. | Một người mới nhận đúng một lời chào. Lỗi cấu hình kênh được ghi lại và các lệnh nhạc vẫn hoạt động. |
| 4. Phát nhạc | Trong `cogs/music.py`, kiểm tra phòng thoại và xử lý lệnh. Trong `music/player.py`, quản lý bài hiện tại, hàng chờ, lặp và kết nối theo từng server. | Phát, dừng, chuyển bài, bật và tắt lặp hoạt động trên server thử nghiệm. |
| 5. Kiểm thử và bàn giao | Viết kiểm thử tự động trong `tests/`, chạy thử trong phòng thoại, viết hướng dẫn cài đặt Windows và vận hành trong `README.md`. | Hoàn thành các tình huống bên dưới và kiểm tra bot khởi động lại được từ cấu hình mẫu. |

## 4. Cấu hình dự kiến

- Dùng Python 3.13, [discord.py có hỗ trợ voice](https://discordpy.readthedocs.io/en/stable/intro.html) phiên bản 2.7 trở lên có [hỗ trợ DAVE](https://discordpy.readthedocs.io/en/stable/whats_new.html#v2-7-0), FFmpeg, aiohttp và python-dotenv.
- Tạo ứng dụng trong [Discord Developer Portal](https://discord.com/developers/applications). Cài bot với phạm vi `bot` và `applications.commands`. Cấp quyền xem kênh, gửi tin nhắn, kết nối và nói trong phòng thoại tương ứng.
- Bật [Server Members Intent](https://discordpy.readthedocs.io/en/stable/intents.html#member-intent) trong Developer Portal và trong mã để nhận sự kiện thành viên mới. Bật `guilds` và `voice_states` trong mã.
- Lưu `DISCORD_TOKEN`, `WELCOME_CHANNEL_ID` và `TEST_GUILD_ID` trong `.env` cho server thử nghiệm. Không đưa token vào mã, nhật ký hoặc Git. Khi mở rộng sang nhiều server, lưu kênh chào riêng theo mã server.
- Chạy bot trên máy tính có Internet trong lúc thử nghiệm. Để bot hoạt động liên tục, duy trì tiến trình trên máy luôn bật.

## 5. Quản lý phát nhạc và kiểm thử

Mỗi server có một tác vụ điều phối phát nhạc. Dùng khóa bất đồng bộ khi thay đổi trạng thái và mã phiên để bỏ qua kết quả tìm kiếm hoặc tín hiệu kết thúc đã cũ. Chỉ lặp khi bài kết thúc bình thường. Nếu luồng lỗi, thử lấy lại địa chỉ một lần rồi báo lỗi và chuyển bài. Không để hai luồng âm thanh phát cùng lúc.

- [ ] Phát A, thêm B rồi C. Khi A kết thúc, bot tự phát B rồi C.
- [ ] Bật lặp khi A đang phát. A lặp lại và B vẫn chờ. Tắt lặp, bot chuyển sang B khi A kết thúc.
- [ ] Dùng `/stop` khi đang lặp hoặc khi đang tìm bài. Bot ở lại phòng và không tự phát lại khi yêu cầu cũ trả kết quả.
- [ ] Rời phòng rồi quay lại trước 5 phút. Bot chỉ tự rời sau khi phòng trống đủ 5 phút liên tục tính từ lần rời cuối cùng.
- [ ] Dùng `/play` với tên không tìm thấy khi A đang phát. A và hàng chờ không bị ảnh hưởng.
- [ ] Hai người thêm bài gần như đồng thời. Hàng chờ giữ thứ tự nhận lệnh kể cả khi truy vấn thứ hai hoàn thành trước.
- [ ] Thử người gọi chưa vào phòng, người ở phòng khác, bot thiếu quyền nói, nguồn nhạc hết thời gian chờ và mất kết nối.
- [ ] Thử hai server cùng lúc. Lệnh dừng hoặc lặp ở server này không ảnh hưởng server kia.
