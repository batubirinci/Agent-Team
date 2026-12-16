# agent-team

Claude Code için bir takım eklentisi: ana sohbet **Lead** olur, işi Analyst, Developer ve QA
rollerine dağıtır; sahibe yalnızca karar gerekince döner. Eklenti dört parçadan oluşur:

- **`agent-team` skill'i** (`skills/agent-team/SKILL.md`): Lead'in akışı. Spec, build, review,
  revise, rapor; her devir Lead üzerinden geçer, roller birbirine doğrudan iş vermez.
- **6 rol ajanı** (`agents/`): `team-analyst`, `team-analyst-high`, `team-developer-sonnet`,
  `team-developer`, `team-qa2`, `team-helper`. Model ve çaba her ajan dosyasının başlığındadır.
  Skill'e göre Analyst 2 ve QA rolleri ajan dosyası değil, Codex CLI (GPT-6 Astra) ile çalışır
  (`skills/agent-team/references/gpt-roles.md`).
- **Bash onay kancası** (`hooks/guard-push.sh`): az sayıdaki yerel inceleme komutunu
  ana uygulamanın politikasına bırakır, geri kalanını kullanıcıya sorar. Yayın yetkisi vermez.
- **Masaüstü pane'i** (`hooks/register.tsx`): kararları, görevleri, rol durumlarını ve kullanım
  yüzdelerini gösterir.

## Kurulum

**Ön koşullar:** POSIX ortam, `/bin/bash`, `/usr/bin/env`, `/usr/bin/python3` (Python 3.9+),
Git ve komut kancalarında [hata halinde engellemeyi](https://code.claude.com/docs/en/hooks#block-the-action-when-a-hook-fails)
destekleyen Claude Code **2.1.295+**. Bu, kanca için alt sınırdır; pane/modül ve rol
araçlarının kullanılan istemci sürümünde ayrıca doğrulanması gerekir. İncelenmiş, sürümü
sabit, çalışma rollerinin değiştiremediği bir eklenti kopyası kullan.

Eklenti yerel bir marketplace olarak kurulur; klasörün kendisi okunur.

```sh
claude plugin marketplace add <repo klasörü>
claude plugin install agent-team@agent-team-local
```

Klasördeki bir değişiklik `/reload-plugins` ile alınır.

## Yetki sınırı

- `PreToolUse:Bash` kancası komut çalıştırmaz ve hiçbir zaman `allow` döndürmez. Yalnız
  `pwd` ile sınırlı, sabit Git durum/kimlik sorguları normal uygulama politikasında kalır.
  Diğer **tüm** Bash komutlarında `ask` beklenir; bu, yerel derleme, test ve yazmalar için de
  ek soru çıkabileceği anlamına gelir. Kanca, etkin eklentide takım modu ve panelden
  bağımsızdır; takım modu kapalıyken de izin sorabilir. Kullanıcı onayı gereken bir
  arka plan adımı onay gelene kadar durur. Komutun güvenli olduğunu tahmin etmek yerine sorar.
  Bozuk/eksik girdi işlemi keser. Başlatma hatası veya 5 saniyelik zaman aşımında
  `onFailure: "block"` ilgili Bash çağrısını engeller. Kanca yoksa, desteklenmiyorsa veya
  istemcide soru sorulamıyorsa yayını durdur; sahibine nedeni bildir ve kurulumu doğrula.
- Yalnız Bash kapsamındadır. **Panel seçimi, komut izni, durum dosyası ve QA GO yayın
  yetkisi değildir.** Kendi çalışma ortamı ve aracı dışında erişimi sınırlandır; genel
  rollere uzak yazma kimliği, canlı veri veya yüklü eklentiye yazma hakkı verme.
  Analistlerin araçları Read, Glob, Grep ile sınırlıdır. Diğer rollerin araç listesi
  işletim sistemi yalıtımı sağlamaz. Ayrı çalışma alanı doğrulanamazsa iş durur.
- Uzak yazma yalnız ayrı, güvenilir yayın adımında yapılır. Sahip hedefi, işlemi ve
  **tam SHA**'yı doğrudan sohbette ayrıca onaylar. Tek kullanımlık bu onay, güncel
  inceleme ve kontrol sonuçlarıyla birlikte yeniden doğrulanır. Uygun
  [GitHub dal koruması](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches),
  zorunlu kontroller, değişiklikte eski onayın düşmesi ve yazıcı kısıtları depoda
  ayrıca kurulmalıdır. Eklenti bu kontrolleri kurmaz. Geçmiş kararlar izin sayılmaz.
- Yerel ana dala otomatik geçiş de varsayılan değildir. Açık proje izni, tek yazıcı,
  güncel tabanla ayrı kopyada birleştirme ve birleşmiş adayın **yazmadan önce** doğrulanması gerekir.
  Bu süreçle duraklatma kuralları `SKILL.md` içindeki Lead talimatlarıdır; Git kilidi,
  işletim sistemi yetkisi veya bağımsız yayın servisi olarak uygulanmış değildir.

## Kullanım

**Takım modunu açmak.** Mod açıkken oturumdaki her mesaj Lead'e gider; `/agent-team` yazmak
gerekmez (slash komutları hariç). Üç yolu var:

- `teamFolders` seçeneğindeki bir klasörde (ya da altında) açılan oturum kendiliğinden takım olur.
- Alt satırdaki **Agent Team** hapına basmak (açıkken `● Agent Team`, kapalıyken `○ Agent Team`).
  Aynı satırdaki **Pane** düğmesi pane'i yeniden açar.
- `/team` yazmak; aç/kapa anahtarıdır.

Mod açılınca pane da açılır. `/team-pane` de pane'i açar.
Yeniden açılan oturumdaki eski görevler bilgi içindir. **Nerede kaldık?** özet ister,
iş başlatmaz. Duraklatma yeniden açmada da sürer; devam için sahip sohbette açıkça
`Devam et` yazar. Kapanmayan alt oturumlar ayrıca bildirilir.

**Terminalde kısayollar.** Pane odaktayken: `1`-`9` karar seçenekleri, `a c d e f g h i j k m n o` görev
ayrıntıları (sırayla), `p` pause/devam, ayrıntıda `b` geri ve `s` Lead'e sor, `r` nerede kaldık (yalnız yeniden açılış uyarısı açıkken);
`esc` odağı sohbete döndürür. Alt satır `◉ agent team` (açık) ya da `○ agent team` (kapalı) der; yanındaki `pane`ye tıklamak pane'i açar.
Pane çizilmiyorken (dar terminal, kapatılmış) prompt üstünde tek satırlık bir şerit bu oturumun `◆ n karar · ◐ n çalışıyor · ✗ n takıldı` sayılarını gösterir (söyleyecek bir şey yoksa şerit yoktur); `ctrl+x tab`'tan sonra `t` pane'i açar. `/team-pane` de açar.

**Pane ne gösterir.** Lead'in yazdığı durum dosyasını canlı gösterir:

- **Senin sıran:** yalnız güncel oturumdaki `Ürün kararı` ve `Takıldı` seçenekleri
  etkileşimlidir. Terminal seçimi yalnız **taslak** yazar; Enter olmadan göndermez,
  taslak yazılamazsa otomatik gönderim yapmaz. Push/PR kartları her yerde salt okunur.
  Son geçerli görüntü ekranda kalsa da bayat, geçersiz veya kapalı modda karar uygulanmaz.
- **Diğer oturumlar:** açık modda bekleyen kararların salt okunur özeti. Kapalı modda
  diğer projelerin özetleri taranmaz. Bir iç olay veya teslim kaydı, sahibi temsil etmez.
- **Görev oturumları:** bağlı alt oturumlar kendi durumlarından görüntülenir; soruları
  ilgili oturumda cevapla. Tam eşleşme yoksa kaydı kullanma. Gönderim, alt oturumun
  kararı uyguladığı anlamına gelmez. Ayrıntı: [Görev oturumları](skills/agent-team/references/task-sessions.md).
- **Görevler:** her görev için 5 aşamalı çizgi (Spec, Build, Review, Revise, Rapor) ve rollerin
  durumu.
- **Ayrıntı:** görev kartındaki **Ayrıntı ›** turları, bulguları, Lead notunu ve kanıt yollarını açar.
- **Kullanım çubukları:** 5 saatlik ve haftalık kullanım yüzdeleri.
- **Pause:** yeni işleri durdurma talebidir. Devam düğmesi tek başına yeniden başlatma izni vermez.

Pane durum dosyasını yarım saniyede bir okur; masaüstünde çalışan rolün noktası yanıp söner, çalışan görevin geçerli aşamasında bir ışık şeridi gezinir ve kartların üstüne gelince vurgu çıkar (terminalde iki hareket var: Lead turu sürerken motorun bekleme satırı çalışan rolü söyler, `QA · inceliyor`; pane'de çalışan rolün `◐`si saniyede bir `◐◓◑◒` döner).

Hangi alanın neyi çizdiği [`skills/agent-team/references/status.md`](skills/agent-team/references/status.md)
içinde.

Durum dosyası yokken pane boş ekranı gösterir. Takım modu açıksa bu "Takım hazır" ekranıdır:
örnek istemler, akış adımları ve rol listesi. Mod kapalıysa "Agent Team kapalı" yazar ve "Bu
sohbette aç" düğmesi çıkar.

## Seçenekler

`.claude-plugin/plugin.json` içindeki `userConfig`:

| Seçenek | Anlamı | Varsayılan |
|---|---|---|
| `teamFolders` | Bu klasörlerde (ve altlarında) açılan oturumlar kendiliğinden Agent Team olur. Virgülle ayrılır, `~` kullanılabilir. | boş |
| `evidenceRoot` | Lead'in raporlarını ve durum dosyasını yazdığı klasör. | `~/agent-team-evidence` |

Etkileşimsiz ayarlamak için JSON nesnesini stdin'den ver (değerler tek satırlık metin olmalı,
verilmeyen seçenekler eski değerini korur):

```sh
echo '{"teamFolders": "~/Projeler", "evidenceRoot": "~/agent-team-evidence"}' \
  | claude plugin configure agent-team@agent-team-local --values-stdin
```

`claude plugin configure agent-team@agent-team-local` seçenekleri ve hangilerinin boş olduğunu
gösterir.

## Durum dosyası

Durumu yalnız eklentinin verdiği tekil yola yaz:
`<evidenceRoot>/status/<proje>--<tam-oturum-kimliği>.json`. Kimlik yoksa geçici,
benzersiz bir yol kullanılır; kararlar salt okunurdur. **Geçiş:** önceki kısa
kimlikli/paylaşılan dosyalar otomatik devralınmaz. Yalnız doğrulanmış oturum içi
`/clear` aktarımı istisnadır. Önceki kayıtlara bakarak izin veya yürütme durumu varsayma.
Biçim: [status.md](skills/agent-team/references/status.md).

## Mutasyon ölçümü

`skills/agent-team/tools/mutate.py` yalnız temiz, gözden çıkarılabilir çalışma alanlarında,
kimlik bilgisi ve canlı bağlantısı olmayan güvenilir bir test çalıştırıcısıyla kullanılır.
Örnek plan kaydı (dosya, kayıtlardan oluşan bir JSON dizisidir):

```json
[{"id":"sum","edits":[{"file":"calc.py","find":"a + b","replace":"a - b","count":1}],"want":"test_sum","want_error":"WRONG_SUM"}]
```

Her işçi önce değiştirilmemiş adayı aynı komut ve kendi dizininde çalıştırır. Güvenilir
raporlayıcı test çerçevesinin gerçek sonuçlarından, her çalışmada **tek** bir satır üretir.
Önce başarılı taban (çıkış 0), sonra örneğin yalnız beklenen doğrulama hatası (çıkış 1):

```text
MUTATION_V1 {"passed":["test_sum","test_other"],"failed":[]}
MUTATION_V1 {"passed":["test_other"],"failed":[{"test":"test_sum","kind":"assertion","error":"WRONG_SUM"}]}
```

Raporlayıcıyı değiştirilen kodun dışında tut; test kimliklerini, beklenmeyen hataları,
atlanan testleri ve çıkış kodunu saklamamalı. Yalnız `(fail)` metni veya `want_error`
olmayan eski plan artık kalite kapısını geçmez. Boş `want` reddedilir. Kısmi zaman aşımı
çıktıları da yeni `--raw-dir` dizinine (varsayılan `<log>.raw`) yazılır; dizin ve
`--log` çalışma kopyasının dışında olmalıdır.

Son stdout satırındaki JSON'da `status: PASS` **ve** süreçte çıkış 0 gerekir. Tüketici
ayrıca beklenen tam HEAD, planlanan kimlikler, her işçinin tabanı ve ham dosya özetlerini
karşılaştırır. Eksik sonuç, çökme, yanlış test veya hata nedeni, zaman aşımı,
temizlik sorunu ya da kirli Git durumu geçişi engeller. Sonuç tek başına QA/yayın izni değildir.

## Geliştirme

```sh
python3 -I tests/test_policy.py -v
python3 -I skills/agent-team/tools/mutate.py --self-check
claude plugin validate .
claude plugin test .
```

İlk iki komut yerel, sentetik kontrollerdir; ağ ve yayın kimliği gerekmez. Son ikisi
desteklenen gerçek istemcide ayrıca çalıştırılır. `tests/*.test.tsx` dosyalarının
hangilerinin koştuğunu çıktıdan kontrol et. Sürüm kabulünde kurulu kanca, bozuk girdi,
zaman aşımı, terminal ve masaüstü davranışlarını yazma yetkisiz bir deneme
ortamında doğrula. Yalnız Python testleri, gerçek istemciyi veya GitHub izinlerini kanıtlamaz.

## Bilinen sınırlar

- Masaüstü, alt satırdaki Agent Team hapını soluk çizer; o yuvada metin renkleri yok sayılır.
  Durum bu yüzden renkle değil düğme türüyle (açık = ana düğme) gösterilir (`hooks/register.tsx`
  içindeki not).
- Bir mod uygulamanın üst araç çubuğuna simge ekleyemez. (Sahibin canlı kullanımdaki gözlemi;
  kodda yok.)
- Eklentinin açtığı pane dar bir pencerede çizilmeden bekleyebilir; `/team-pane` onu açar.
  (Sahibin canlı kullanımdaki gözlemi; kodda yok.)
