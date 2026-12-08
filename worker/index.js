/**
 * ezan-plus-tetikleyici — Cloudflare Worker Zamanlayıcı
 * "2 Prime-Time Video + 1 Sabah Story" Yüksek Tutundurma Mimarisi:
 * - 08:30 TSİ (05:30 UTC): Kur'an Sözlüğü (Yalnızca 9:16 Instagram Story)
 * - 11:15 TSİ (08:15 UTC): Öğle Prime-Time Video (Pzt/Çar/Cum/Cmt: Sahih Hadis, Sal/Per/Paz: Kur'an Tilaveti)
 * - 17:45 TSİ (14:45 UTC): Akşam Prime-Time Video (Her gün: Günün Duası)
 * Not: GitHub Actions katmanında doğal dakika varyansı (jitter) ve YouTube'da +75..105 dk private publishAt ısınması uygulanır.
 */

export default {
  async scheduled(event, env, ctx) {
    if (!env.GITHUB_PAT || !env.GITHUB_REPO) {
      console.error("GITHUB_PAT veya GITHUB_REPO eksik!");
      return;
    }

    const now = new Date();
    const utcHours = now.getUTCHours();
    const utcMinutes = now.getUTCMinutes();
    const tsiDate = new Date(now.getTime() + 3 * 3600 * 1000);
    const tsiHours = tsiDate.getUTCHours();
    const tsiDay = tsiDate.getUTCDay(); // 0=Paz, 1=Pzt, 2=Sal, 3=Çar, 4=Per, 5=Cum, 6=Cmt
    const saatEtiket = `${String(tsiHours).padStart(2, "0")}:${String(utcMinutes).padStart(2, "0")} TSİ`;

    let tur = null;
    let slotAdi = null;
    const cron = event.cron;

    if (cron === "30 5 * * *" || (utcHours === 5 && utcMinutes >= 25 && utcMinutes <= 35)) {
      tur = "kelime";
      slotAdi = "1. Slot: Kur'an Sözlüğü Story (08:30 TSİ)";
    } else if (cron === "15 8 * * *" || (utcHours === 8 && utcMinutes >= 10 && utcMinutes <= 25)) {
      // Pzt(1), Çar(3), Cum(5), Cmt(6) -> Sahih Hadis | Sal(2), Per(4), Paz(0) -> Kur'an Tilaveti
      const hadisGunleri = new Set([1, 3, 5, 6]);
      tur = hadisGunleri.has(tsiDay) ? "hadis" : "reels";
      slotAdi = tur === "hadis"
        ? "2. Slot (Öğle Prime): Sahih Hadis Videosu (11:15 TSİ + Jitter)"
        : "2. Slot (Öğle Prime): Kur'an Tilaveti Reels (11:15 TSİ + Jitter)";
    } else if (cron === "45 14 * * *" || (utcHours === 14 && utcMinutes >= 40 && utcMinutes <= 55)) {
      tur = "dua";
      slotAdi = "3. Slot (Akşam Prime): Günün Duası Videosu (17:45 TSİ + Jitter)";
    } else {
      console.log(`[Zamanlayıcı] ${saatEtiket} (cron: ${cron}) - Aktif bir yayın slotu yok, atlanıyor.`);
      return;
    }

    const url = `https://api.github.com/repos/${env.GITHUB_REPO}/dispatches`;
    console.log(`[Zamanlayıcı] GitHub Actions tetikleniyor: ${env.GITHUB_REPO} (${saatEtiket} - ${tur.toUpperCase()} - ${slotAdi})`);

    const res = await fetch(url, {
      method: "POST",
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${env.GITHUB_PAT}`,
        "User-Agent": "EzanPlus-CloudflareWorker",
      },
      body: JSON.stringify({
        event_type: "gunluk_yayin",
        client_payload: {
          tetikleyen: "cloudflare_cron",
          tur: tur,
          slot: slotAdi,
          saat: saatEtiket,
          cron: event.cron,
          auto_publish: true,
        },
      }),
    });

    console.log(`[Zamanlayıcı] Yanıt: ${res.status}`);
  },

  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    // Manuel test veya acil durum tetiklemesi: /tetikle?tur=reels|hadis|dua|kelime
    if (url.pathname === "/tetikle") {
      if (!env.GITHUB_PAT || !env.GITHUB_REPO) {
        return new Response("Hata: GITHUB_PAT veya GITHUB_REPO ayarlanmamış.", { status: 500 });
      }

      const tur = url.searchParams.get("tur") || "reels";
      const tema = url.searchParams.get("tema") || "";
      const auto = url.searchParams.get("auto") !== "false";

      const ghUrl = `https://api.github.com/repos/${env.GITHUB_REPO}/dispatches`;
      const res = await fetch(ghUrl, {
        method: "POST",
        headers: {
          Accept: "application/vnd.github+json",
          Authorization: `Bearer ${env.GITHUB_PAT}`,
          "User-Agent": "EzanPlus-CloudflareWorker",
        },
        body: JSON.stringify({
          event_type: "gunluk_yayin",
          client_payload: {
            tetikleyen: "manuel_web",
            tur: tur,
            tema: tema,
            auto_publish: auto,
          },
        }),
      });

      return new Response(
        `✅ Ezan Plus ${tur.toUpperCase()} üretimi tetiklendi!\n` +
        `GitHub API Yanıt Kodu: ${res.status}\n` +
        `Parametreler: tur=${tur}, tema=${tema || "otomatik"}, auto=${auto}`
      );
    }

    return new Response(
      "🕌 Ezan Plus Zamanlayıcı Servisi Aktif (2 Prime-Time Video + 1 Sabah Story).\n\n" +
      "📅 Günlük Çizelge (TSİ):\n" +
      "1. 08:30 TSİ — 📚 Kur'an Sözlüğü (Yalnızca 9:16 Instagram Story)\n" +
      "2. 11:15 TSİ — 📜/📖 Öğle Prime Video (Pzt/Çar/Cum/Cmt: Sahih Hadis, Sal/Per/Paz: Kur'an Tilaveti; YT ~12:45 TSİ Planlı Isınma)\n" +
      "3. 17:45 TSİ — 🤲 Akşam Prime Video (Günün Duası; IG/FB ~17:55 TSİ, YT ~19:15 TSİ Planlı Isınma)\n\n" +
      "Manuel tetiklemek için: /tetikle?tur=reels (veya hadis, dua, kelime)"
    );
  },
};
