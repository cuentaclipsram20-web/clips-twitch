# Clips de Twitch automáticos

Vigila a tus streamers de Twitch cada 5 minutos. Cuando uno termina un directo:

1. Coge los clips más vistos que han hecho los espectadores durante ese directo.
2. Analiza el chat del VOD para encontrar momentos con mucho jaleo que nadie ha clipeado.
3. Los pasa a vertical 9:16 (menos de 60 s), con subtítulos grandes estilo TikTok.
4. Te los manda al móvil por Telegram (y quedan 7 días en la pestaña *Actions* de GitHub).

## Secretos necesarios (Settings → Secrets and variables → Actions)

| Nombre | Qué es |
|---|---|
| `TWITCH_CLIENT_ID` | ID de cliente de tu aplicación de dev.twitch.tv |
| `TWITCH_CLIENT_SECRET` | Secreto de cliente de esa aplicación |
| `TELEGRAM_BOT_TOKEN` | Token que te dio @BotFather |

## Cosas que puedes cambiar

- `config.yaml`: streamers, número de clips, duración, posición de la facecam, hashtags.
- `keywords.txt`: palabras de tendencia (pega aquí las del informe diario).

## Probar sin esperar a que acabe un directo

Pestaña *Actions* → *Clips de Twitch* → *Run workflow* → escribe un usuario (por ejemplo `illojuan`) → *Run workflow*.
Procesa el último VOD de ese streamer y te manda los clips en unos 20 a 40 minutos.

## Archivos

- `src/main.py`: lógica principal (`check` vigila, `process` genera los clips).
- `src/twitch_api.py`: API de Twitch y lectura del chat de los VODs.
- `src/moments.py`: elección de los mejores momentos.
- `src/render.py`: descarga, transcripción, subtítulos y paso a vertical.
- `src/telegram.py`: envío al móvil.
- `.github/workflows/clips.yml`: la tarea programada de GitHub.
- `state.json`: memoria del bot (quién estaba en directo). No lo toques.
