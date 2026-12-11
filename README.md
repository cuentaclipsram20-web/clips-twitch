# Clips de Twitch automáticos

Vigila a tus streamers de Twitch cada 5 minutos. Cuando uno termina un directo:

1. Reúne candidatos: los clips más vistos de los espectadores (sin repetidos) y picos de chat del VOD.
2. Claude ve cada candidato (fotogramas, transcripción y chat), lo puntúa del 1 al 10 y recorta el tramo bueno.
3. Solo los que pasan del mínimo se montan: cámara del streamer arriba (2/5), gameplay abajo (3/5),
   gancho en grande los 3 primeros segundos y subtítulos estilo TikTok.
4. Te los manda al móvil por Telegram (y quedan 7 días en la pestaña *Actions* de GitHub).

Extras (todo gratis, con la API de Twitch y Gemini; se configuran en `config.yaml`):

- **Streamers en auge** (cada día desde las 11:00): mira cada hora los directos en español más vistos y,
  si alguno que no sigues está creciendo, te lo propone por Telegram con botones ✅ / ❌. Si pulsas ✅,
  se añade solo a `config.yaml`.
- **Clips de tendencia** (cada día): los clips más vistos de las últimas 24 h de streamers que no sigues,
  montados igual que los demás. Solo te llegan a Telegram, no se publican.
- **Recopilatorio semanal** (domingos desde las 17:00): lo mejor de la semana de tus streamers en un vídeo
  vertical de 1 a 3 minutos, que se publica en TikTok con las mismas reglas que los clips normales.

## Secretos necesarios (Settings → Secrets and variables → Actions)

| Nombre | Qué es |
|---|---|
| `TWITCH_CLIENT_ID` | ID de cliente de tu aplicación de dev.twitch.tv |
| `TWITCH_CLIENT_SECRET` | Secreto de cliente de esa aplicación |
| `TELEGRAM_BOT_TOKEN` | Token que te dio @BotFather |
| `ANTHROPIC_API_KEY` | (Opcional, recomendado) Clave de la API de Claude: puntúa los momentos y escribe los ganchos |

## Cosas que puedes cambiar

- `config.yaml`: streamers, número de clips, duración, posición de la facecam, hashtags.
- `keywords.txt`: palabras de tendencia (pega aquí las del informe diario).

## Probar sin esperar a que acabe un directo

Pestaña *Actions* → *Clips de Twitch* → *Run workflow* → escribe un usuario (por ejemplo `illojuan`) → *Run workflow*.
Procesa el último VOD de ese streamer y te manda los clips en unos 20 a 40 minutos.

Para probar los extras, en el mismo sitio escribe `descubrir` o `recopilatorio` en el segundo campo.

## Archivos

- `src/main.py`: lógica principal (`check` vigila, `process` genera los clips).
- `src/twitch_api.py`: API de Twitch y lectura del chat de los VODs.
- `src/moments.py`: elección de los mejores momentos.
- `src/render.py`: descarga, transcripción, subtítulos y paso a vertical.
- `src/extras.py`: streamers en auge, clips de tendencia y recopilatorio semanal.
- `src/telegram.py`: envío al móvil.
- `.github/workflows/clips.yml`: la tarea programada de GitHub.
- `state.json`: memoria del bot (quién estaba en directo). No lo toques.
