"""
Telegram Bot — interactive trading bot with inline keyboard approval flow.

Commands: /start, /status, /positions, /history, /stats, /pairs,
          /balance, /close, /settings, /analyze, /autotrade
"""

import asyncio
import logging
import os
from typing import Optional

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import Conflict as TelegramConflict
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

from core.utils import get_logger, load_json_config
from core.signal_engine import Signal
from notifications.signal_formatter import (
    format_signal,
    format_position_summary,
    format_daily_stats,
    format_balance,
    format_trade_history,
    format_leverage_keyboard,
    format_amount_keyboard,
    format_confirmation,
    CONCEPT_DISPLAY,
)
from notifications.approval_handler import ApprovalHandler

logger = get_logger(__name__)


class TelegramBot:
    """Interactive Telegram bot for signal delivery and trade management."""

    def __init__(
        self,
        token: str,
        chat_id: int,
        approval_handler: Optional[ApprovalHandler] = None,
        exchange=None,
        journal=None,
        scanner=None,
        config: Optional[dict] = None,
    ):
        self.token = token
        self.chat_id = chat_id
        self.approval_handler = approval_handler or ApprovalHandler()
        self.exchange = exchange
        self.journal = journal
        self.scanner = scanner
        self.config = config or {}

        self.app: Optional[Application] = None
        self._running = False

    async def start(self) -> None:
        """Initialize and start the Telegram bot."""
        # Suppress Conflict traceback spam from python-telegram-bot internal polling.
        # During Railway redeploys, old and new instances overlap briefly, causing
        # expected Conflict errors.  Suppress ALL internal telegram loggers that
        # might print these tracebacks.
        for _nl in (
            "telegram.ext.Updater",           # default_error_callback traceback
            "telegram.Bot",
            "telegram.ext.Extbot",
            "telegram.request.Baserequest",
            "telegram.request.Httpxrequest",
        ):
            _l = logging.getLogger(_nl)
            _l.setLevel(logging.CRITICAL)
            _l.propagate = False

        # Safety net: catch Conflict exceptions that slip through asyncio's loop
        _orig_handler = asyncio.get_event_loop().get_exception_handler()

        def _conflict_filter(loop, context):
            exc = context.get("exception")
            if isinstance(exc, TelegramConflict):
                return  # silently discard — transient redeploy noise
            if _orig_handler:
                _orig_handler(loop, context)
            else:
                loop.default_exception_handler(context)

        asyncio.get_event_loop().set_exception_handler(_conflict_filter)

        self.app = (
            Application.builder()
            .token(self.token)
            .build()
        )

        # Register command handlers
        self.app.add_handler(CommandHandler("start", self._cmd_start))
        self.app.add_handler(CommandHandler("status", self._cmd_status))
        self.app.add_handler(CommandHandler("positions", self._cmd_positions))
        self.app.add_handler(CommandHandler("history", self._cmd_history))
        self.app.add_handler(CommandHandler("stats", self._cmd_stats))
        self.app.add_handler(CommandHandler("pairs", self._cmd_pairs))
        self.app.add_handler(CommandHandler("balance", self._cmd_balance))
        self.app.add_handler(CommandHandler("close", self._cmd_close))
        self.app.add_handler(CommandHandler("settings", self._cmd_settings))
        self.app.add_handler(CommandHandler("analyze", self._cmd_analyze))
        self.app.add_handler(CommandHandler("autotrade", self._cmd_autotrade))
        self.app.add_handler(CommandHandler("track", self._cmd_track))
        self.app.add_handler(CommandHandler("help", self._cmd_help))

        # Callback query handler for inline buttons
        self.app.add_handler(CallbackQueryHandler(self._handle_callback))

        # Plain text → treat as coin name and trigger analyze
        self.app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self._handle_text))

        # Swallow Conflict errors that arise in the normal polling cycle when an
        # old container is still alive after a redeploy (expected transient state).
        self.app.add_error_handler(self._on_polling_error)

        await self.app.initialize()

        # Retry polling start — old instance may still be polling during redeploy
        max_retries = 3
        for attempt in range(max_retries):
            try:
                await self.app.bot.delete_webhook(drop_pending_updates=True)
                await self.app.start()
                await self.app.updater.start_polling(
                    drop_pending_updates=True,
                    allowed_updates=["message", "callback_query"],
                )
                break
            except TelegramConflict:
                if attempt < max_retries - 1:
                    wait = (attempt + 1) * 5
                    logger.warning(
                        "Telegram conflict (attempt %d/%d), old instance still polling — retrying in %ds",
                        attempt + 1, max_retries, wait,
                    )
                    # Stop app before retry (it was started above)
                    try:
                        await self.app.stop()
                    except Exception:
                        pass
                    await asyncio.sleep(wait)
                else:
                    logger.error(
                        "Telegram conflict persists after %d retries — bot commands won't work",
                        max_retries,
                    )

        self._running = True
        logger.info("Telegram bot started")

    async def _on_polling_error(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Application-level error handler.

        Silently discards TelegramConflict errors that occur when an old container
        is still polling after a redeploy.  All other errors are logged normally.
        """
        if isinstance(context.error, TelegramConflict):
            return  # transient — resolves once the old instance shuts down
        logger.error("Telegram error: %s", context.error, exc_info=context.error)

    async def stop(self) -> None:
        """Stop the Telegram bot."""
        if self.app and self._running:
            await self.app.updater.stop()
            await self.app.stop()
            await self.app.shutdown()
            self._running = False
            logger.info("Telegram bot stopped")

    async def send_signal(self, signal: Signal) -> None:
        """Send a trading signal with chart + approval buttons."""
        if not self.app:
            logger.error("Bot not started")
            return

        # Generate chart if scanner has data
        chart_path = None
        chart_bytes = None
        try:
            if self.scanner and self.scanner.exchange:
                from notifications.chart_generator import extract_analysis_data, generate_chart
                # Use signal's own timeframe for chart candles, while keeping
                # the scan hierarchy for multi-timeframe context overlays.
                htf = signal.metadata.get("scan_htf") or self.config.get("timeframes", {}).get("htf", "4h")
                mtf = signal.metadata.get("scan_mtf") or self.config.get("timeframes", {}).get("mtf", "1h")
                ltf = signal.metadata.get("scan_ltf") or self.config.get("timeframes", {}).get("ltf", "15m")
                chart_tf = (signal.timeframe or ltf).lower()
                df_dict = {}
                fetch_tfs = []
                for tf in (htf, mtf, ltf, chart_tf):
                    if tf and tf not in fetch_tfs:
                        fetch_tfs.append(tf)
                for tf in fetch_tfs:
                    df_dict[tf] = await self.scanner.exchange.get_ohlcv(signal.pair, tf, limit=500)
                from core.signal_engine import run_core_analysis
                swing_lengths = {"4h": 5, "1h": 3, "15m": 2, "1d": 7, "1w": 10}
                for tf_name, df_tf in df_dict.items():
                    run_core_analysis(df_tf, swing_lengths.get(tf_name, 5), timeframe=tf_name)
                chart_df = df_dict.get(chart_tf)
                if chart_df is None or (hasattr(chart_df, 'empty') and chart_df.empty):
                    chart_df = df_dict.get(mtf)
                if chart_df is None or (hasattr(chart_df, 'empty') and chart_df.empty):
                    chart_df = list(df_dict.values())[-1]
                sig_config = dict(self.config)
                sig_config["timeframes"] = {"htf": htf, "mtf": mtf, "ltf": ltf}
                chart_data = extract_analysis_data(signal.pair, df_dict, sig_config, signal)
                chart_data["timeframe"] = chart_tf.upper()
                chart_data["score"] = signal.confidence_score
                result = generate_chart(signal.pair, chart_df, chart_data, signal=signal)
                if isinstance(result, tuple):
                    chart_path, chart_bytes = result
                else:
                    chart_path = result
        except Exception as e:
            logger.warning("Signal chart generation failed: %s", e, exc_info=True)

        message_text, keyboard = format_signal(signal)

        # Build chart caption upfront (used for both main chat and channel)
        pair_clean = signal.pair.replace("/", "")
        tf_str = signal.timeframe or ""
        dir_emoji = "\U0001f7e2" if signal.direction == "long" else "\U0001f534"
        dir_label = "LONG" if signal.direction == "long" else "SHORT"
        chart_caption = f"{dir_emoji} {pair_clean} {tf_str} | {dir_label}"

        try:
            # Send chart first if available
            if chart_path:
                import os
                if os.path.exists(chart_path):
                    logger.info("Sending signal chart: %s (%d bytes)", chart_path, os.path.getsize(chart_path))
                    try:
                        with open(chart_path, "rb") as photo:
                            await self.app.bot.send_photo(
                                chat_id=self.chat_id, photo=photo,
                                caption=chart_caption,
                            )
                    except Exception as e:
                        logger.error("Failed to send signal chart: %s", e, exc_info=True)
                else:
                    logger.error("Signal chart file not found: %s", chart_path)

            # Save chart to DB for dashboard
            if chart_bytes and self.scanner and hasattr(self.scanner, "signal_tracker"):
                try:
                    await self.scanner.signal_tracker.save_chart(
                        signal.pair, signal.direction, chart_bytes
                    )
                except Exception as e:
                    logger.warning("Failed to save chart to DB: %s", e)

            msg = await self.app.bot.send_message(
                chat_id=self.chat_id,
                text=message_text,
                parse_mode="HTML",
                reply_markup=keyboard,
            )

            # Register in approval handler
            await self.approval_handler.add_signal(
                signal, message_id=msg.message_id, chat_id=self.chat_id
            )

            # Forward signal to channel (without buttons)
            channel_id = int(os.environ.get("TELEGRAM_SIGNAL_CHANNEL_ID", 0)) or self.config.get("telegram", {}).get("signal_channel_id")
            if channel_id:
                try:
                    if chart_path:
                        import os
                        if os.path.exists(chart_path):
                            with open(chart_path, "rb") as photo:
                                await self.app.bot.send_photo(
                                    chat_id=channel_id, photo=photo,
                                    caption=chart_caption,
                                )
                    await self.app.bot.send_message(
                        chat_id=channel_id,
                        text=message_text,
                        parse_mode="HTML",
                    )
                except Exception as e:
                    logger.warning("Failed to forward signal to channel: %s", e)

        except Exception as e:
            logger.error("Failed to send signal via Telegram: %s", e)

    async def send_message(self, text: str, parse_mode: str = "HTML") -> None:
        """Send a plain text message."""
        if not self.app:
            return

        try:
            await self.app.bot.send_message(
                chat_id=self.chat_id,
                text=text,
                parse_mode=parse_mode,
            )
        except Exception as e:
            logger.error("Failed to send Telegram message: %s", e)

    # --- Authorization ---

    def _is_authorized(self, update: Update) -> bool:
        """Check if the message/callback comes from the configured chat_id."""
        chat = update.effective_chat
        if chat and chat.id == self.chat_id:
            return True
        user = update.effective_user
        logger.warning("UNAUTHORIZED Telegram access: chat_id=%s user=%s", chat.id if chat else "?", user.username if user else "?")
        return False

    # --- Command Handlers ---

    async def _cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.message.reply_text(
            "\U0001f916 <b>TradeAI Bot</b>\n\n"
            "ICT/SMC Price Action trading botu aktif.\n\n"
            "Komutlar:\n"
            "/status — Bot durumu\n"
            "/positions — Açık pozisyonlar\n"
            "/history — İşlem geçmişi\n"
            "/stats — Günlük istatistikler\n"
            "/pairs — Takip edilen pariler\n"
            "/balance — Bakiye\n"
            "/close — Pozisyon kapat\n"
            "/analyze — Detaylı analiz\n"
            "/autotrade — Oto-trade ayarları\n"
            "/settings — Ayarlar\n"
            "/help — Yardım",
            parse_mode="HTML",
        )

    async def _cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        mode = self.config.get("mode", "signal_only")
        auto = self.config.get("auto_trade", {})
        auto_enabled = auto.get("enabled", False)

        exchange_status = "\u2705 Bağlı" if self.exchange else "\u274c Bağlı değil"
        scanner_status = "\u2705 Aktif" if self.scanner else "\u26a0\ufe0f Pasif"

        pending = self.approval_handler.pending_count
        open_trades = len(await self.journal.get_open_trades()) if self.journal else 0

        text = (
            f"\U0001f4ca <b>Bot Durumu</b>\n\n"
            f"Mod: {mode.upper()}\n"
            f"Oto-Trade: {'AKTIF' if auto_enabled else 'PASIF'}\n"
            f"Exchange: {exchange_status}\n"
            f"Scanner: {scanner_status}\n"
            f"Bekleyen Sinyal: {pending}\n"
            f"Açık İşlem: {open_trades}\n"
        )
        await update.message.reply_text(text, parse_mode="HTML")

    async def _cmd_positions(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        if not self.exchange:
            await update.message.reply_text("\u274c Exchange bağlı değil.")
            return

        try:
            positions = await self.exchange.get_open_positions()
            pos_list = [
                {
                    "symbol": p.symbol,
                    "side": p.side,
                    "entry": p.entry_price,
                    "amount": p.amount,
                    "pnl": p.unrealized_pnl,
                    "leverage": p.leverage,
                }
                for p in positions
            ]
            text = format_position_summary(pos_list)
        except Exception as e:
            text = f"\u274c Pozisyonlar alınamadı: {e}"

        await update.message.reply_text(text, parse_mode="HTML")

    async def _cmd_history(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        if not self.journal:
            await update.message.reply_text("\u274c Journal yapılandırılmamış.")
            return

        trades = await self.journal.get_trade_history(limit=10)
        text = format_trade_history(trades)
        await update.message.reply_text(text, parse_mode="HTML")

    async def _cmd_stats(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        if not self.journal:
            await update.message.reply_text("\u274c Journal yapılandırılmamış.")
            return

        stats = await self.journal.get_daily_stats()
        text = format_daily_stats(stats)
        await update.message.reply_text(text, parse_mode="HTML")

    async def _cmd_pairs(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        pairs_config = self.config.get("pairs", {})
        crypto = pairs_config.get("crypto", [])
        forex = pairs_config.get("forex", [])

        text = "\U0001f4ca <b>Takip Edilen Pariler</b>\n\n"

        if crypto:
            text += "\U0001f4b0 <b>Kripto:</b>\n"
            text += ", ".join(crypto) + "\n\n"
        if forex:
            text += "\U0001f4b1 <b>Forex:</b>\n"
            text += ", ".join(forex) + "\n"

        if not crypto and not forex:
            text += "Henüz pari eklenmemiş."

        await update.message.reply_text(text, parse_mode="HTML")

    async def _cmd_balance(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        if not self.exchange:
            await update.message.reply_text("\u274c Exchange bağlı değil.")
            return

        try:
            balance = await self.exchange.get_balance()
            text = format_balance(balance)
        except Exception as e:
            text = f"\u274c Bakiye alınamadı: {e}"

        await update.message.reply_text(text, parse_mode="HTML")

    async def _cmd_close(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        if not context.args:
            if not self.exchange:
                await update.message.reply_text("\u274c Exchange bağlı değil.")
                return

            # No pair specified — show open positions as buttons
            try:
                positions = await self.exchange.get_open_positions()
                if not positions:
                    await update.message.reply_text(
                        "\u2705 Açık pozisyon yok."
                    )
                    return

                rows = []
                for p in positions:
                    side_emoji = "\U0001f7e2" if p.side == "long" else "\U0001f534"
                    label = f"{side_emoji} {p.symbol} {p.side.upper()}"
                    rows.append([
                        InlineKeyboardButton(
                            label, callback_data=f"closepos_{p.symbol}"
                        )
                    ])
                rows.append([
                    InlineKeyboardButton(
                        "\u274c İptal", callback_data="closepos_cancel"
                    )
                ])
                keyboard = InlineKeyboardMarkup(rows)
                await update.message.reply_text(
                    "\u26a0\ufe0f <b>Kapatılacak pozisyonu seçin:</b>",
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )
            except Exception as e:
                await update.message.reply_text(f"\u274c Pozisyonlar alınamadı: {e}")
            return

        pair = context.args[0].upper()
        if "/" not in pair:
            pair = pair + "/USDT"

        if not self.exchange:
            await update.message.reply_text("\u274c Exchange bağlı değil.")
            return

        # Confirm before closing
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "\u2705 Kapat", callback_data=f"closepos_{pair}"
                    ),
                    InlineKeyboardButton(
                        "\u274c İptal", callback_data="closepos_cancel"
                    ),
                ]
            ]
        )

        await update.message.reply_text(
            f"\u26a0\ufe0f <b>{pair}</b> pozisyonunu kapatmak istiyor musunuz?",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _cmd_settings(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        conf_threshold = self.config.get("confidence_threshold", 60)
        scan_interval = self.config.get("scan_interval", 60)
        auto = self.config.get("auto_trade", {})

        text = (
            f"\u2699\ufe0f <b>Ayarlar</b>\n\n"
            f"Güven Eşiği: {conf_threshold}\n"
            f"Tarama Araligi: {scan_interval}s\n"
            f"Oto-Trade: {'Aktif' if auto.get('enabled') else 'Pasif'}\n"
            f"  Min Güven: {auto.get('min_confidence', 85)}\n"
            f"  Max Leverage: {auto.get('max_leverage', 3)}\n"
            f"  Max Miktar: %{auto.get('max_amount_pct', 10)}\n"
        )
        await update.message.reply_text(text, parse_mode="HTML")

    def _build_pair_selection_keyboard(self, callback_prefix: str, max_show: int = 15) -> InlineKeyboardMarkup:
        """Build inline keyboard with available pairs for selection."""
        try:
            pairs_config = load_json_config("config/pairs.json")
        except Exception:
            pairs_config = self.config.get("pairs", {})

        crypto = pairs_config.get("crypto", [])
        # Show top pairs (sorted by importance — first ones in the list)
        show_pairs = crypto[:max_show]

        # Build rows of 3 buttons each
        rows = []
        row = []
        for pair in show_pairs:
            label = pair.replace("/USDT", "")
            row.append(
                InlineKeyboardButton(label, callback_data=f"{callback_prefix}{pair}")
            )
            if len(row) == 3:
                rows.append(row)
                row = []
        if row:
            rows.append(row)

        return InlineKeyboardMarkup(rows)

    # --- Analyze Flow: Keyboard Builders ---

    def _build_tf_keyboard(self, pair: str) -> InlineKeyboardMarkup:
        """Build timeframe selection keyboard for analyze flow."""
        TF_OPTIONS = [
            ("\U0001f552 15 Dakika", "15m"),
            ("\U0001f553 1 Saat", "1h"),
            ("\U0001f554 4 Saat", "4h"),
        ]
        rows = []
        for label, tf_key in TF_OPTIONS:
            rows.append([
                InlineKeyboardButton(label, callback_data=f"aztf_{pair}_{tf_key}")
            ])
        return InlineKeyboardMarkup(rows)

    def _build_style_keyboard(self, pair: str, tf: str) -> InlineKeyboardMarkup:
        """Build trade style selection keyboard for analyze flow."""
        return InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "\u26a1 Scalp - Hızlı İşlemler",
                callback_data=f"azst_{pair}_{tf}_scalp",
            )],
            [InlineKeyboardButton(
                "\U0001f4ca Günlük - Gün içi işlemler",
                callback_data=f"azst_{pair}_{tf}_daily",
            )],
        ])

    def _build_refresh_keyboard(
        self, pair: str, tf: str, style: str, signal=None,
    ) -> InlineKeyboardMarkup:
        """Build result keyboard with optional approve/reject + refresh."""
        rows = []
        if signal:
            rows.append([
                InlineKeyboardButton(
                    "\u2705 ONAYLA",
                    callback_data=f"approve_{signal.pair}_{signal.direction}",
                ),
                InlineKeyboardButton(
                    "\u274c REDDET",
                    callback_data=f"reject_{signal.pair}_{signal.direction}",
                ),
            ])
        rows.append([
            InlineKeyboardButton(
                "\U0001f504 YENILE",
                callback_data=f"azr_{pair}_{tf}_{style}",
            ),
        ])
        return InlineKeyboardMarkup(rows)

    def _build_dual_setup_keyboard(
        self, pair: str, setups: list,
    ) -> InlineKeyboardMarkup:
        """Build keyboard for dual-setup analysis results."""
        rows = []
        for i, s in enumerate(setups[:2], 1):
            sig = s.get("signal")
            if sig:
                _concept_raw = s.get("concept_name", f"s{i}")
                concept = CONCEPT_DISPLAY.get(_concept_raw, _concept_raw.replace("_", " ").title())
                conf = s.get("confidence", 0)
                rows.append([
                    InlineKeyboardButton(
                        f"\u2705 Setup {i}: {concept} ({conf}/100)",
                        callback_data=f"approve_{sig.pair}_{sig.direction}_s{i}",
                    ),
                    InlineKeyboardButton(
                        f"\u274c",
                        callback_data=f"reject_{sig.pair}_{sig.direction}_s{i}",
                    ),
                ])
        rows.append([
            InlineKeyboardButton(
                "\U0001f504 YENILE",
                callback_data=f"azr_{pair}",
            ),
        ])
        return InlineKeyboardMarkup(rows)

    # --- Text handler: coin name → analyze ---

    async def _handle_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle plain text messages — treat as coin name and trigger analyze."""
        if not self._is_authorized(update):
            return
        text = update.message.text.strip().upper()

        if not text or len(text) > 20:
            return

        pair = text.replace("USDT", "").replace("/", "").replace("-", "")
        if not pair.isalpha():
            return

        pair = pair + "/USDT"
        await self._run_analyze(update.message, pair)

    # --- Analyze Flow: Command + Callbacks ---

    async def _cmd_analyze(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        if not context.args:
            keyboard = self._build_pair_selection_keyboard("az_")
            await update.message.reply_text(
                "\U0001f50d <b>Analiz edilecek pariyi seçin:</b>",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
            return

        pair = context.args[0].upper()
        if "/" not in pair:
            pair = pair + "/USDT"

        await self._run_analyze(update.message, pair)

    async def _run_analyze(self, message, pair: str) -> None:
        """Run dual-setup analysis for a pair. BTC 4H → Token 4H → 1H → 15m."""
        await message.reply_text(
            f"\U0001f50d <b>{pair}</b> analiz ediliyor...\n"
            f"\U0001f4ca 4H \u2192 1H \u2192 15m tarama",
            parse_mode="HTML",
        )

        if not self.scanner:
            await message.reply_text("\u26a0\ufe0f Scanner aktif de\u011fil.")
            return

        try:
            result = await self.scanner.analyze_pair(pair)
            analysis_text = result.get("analysis_text", "")
            setups = result.get("setups", [])
            has_setup = result.get("has_setup", False)
            chart_path = result.get("chart_path")
            chart_caption = result.get("chart_caption", "")

            # Send chart
            if chart_path:
                import os
                if os.path.exists(chart_path):
                    try:
                        with open(chart_path, "rb") as photo:
                            await message.reply_photo(photo=photo, caption=chart_caption, parse_mode="HTML")
                    except Exception as e:
                        logger.error("Failed to send chart photo: %s", e, exc_info=True)

            # Build keyboard
            keyboard = self._build_dual_setup_keyboard(pair, setups)

            msg = await message.reply_text(
                analysis_text, parse_mode="HTML", reply_markup=keyboard,
            )

            # Register setups for approval
            for s in setups:
                sig = s.get("signal")
                if sig:
                    await self.approval_handler.add_signal(
                        sig, message_id=msg.message_id, chat_id=self.chat_id,
                    )

        except Exception as e:
            logger.error("Analyze command failed for %s: %s", pair, e)
            await message.reply_text(f"\u274c Analiz hatasi: {e}")

    async def _cmd_autotrade(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_authorized(update):
            return
        auto = self.config.get("auto_trade", {})
        current = auto.get("enabled", False)

        if context.args and context.args[0].lower() in ("on", "off"):
            new_state = context.args[0].lower() == "on"
            auto["enabled"] = new_state
            emoji = "\u2705" if new_state else "\u274c"
            await update.message.reply_text(
                f"{emoji} Oto-Trade: {'AKTIF' if new_state else 'PASIF'}"
            )
        else:
            emoji = "\u2705" if current else "\u274c"
            risk_r = auto.get("risk_r_usdt", 20.0)
            lev = auto.get("leverage", 20)
            margin = auto.get("margin_mode", "isolated")
            max_pos = auto.get("max_concurrent_positions", 10)
            text = (
                f"\U0001f916 <b>Oto-Trade</b>: {emoji} {'AKTIF' if current else 'PASIF'}\n\n"
                f"Risk: ${risk_r:.0f}/trade\n"
                f"Leverage: {lev}x ({margin})\n"
                f"Max pozisyon: {max_pos}\n\n"
                f"Kullanım:\n"
                f"/autotrade on — Aktifleştir\n"
                f"/autotrade off — Pasifleştir\n"
            )
            await update.message.reply_text(text, parse_mode="HTML")

    async def _cmd_track(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Register an existing exchange position with PositionManager.

        Usage: /track NEAR  (uses latest active signal from DB for entry/SL/TP)
        """
        if not self._is_authorized(update):
            return

        if not context.args:
            await update.message.reply_text(
                "Kullanım: /track SYMBOL\nÖrnek: /track NEAR\n\n"
                "Bu komut, botun hata verdiği ama senin manuel açtığın pozisyonları "
                "bot takibine alır. DB'deki aktif sinyali kullanır."
            )
            return

        if not self.scanner or not self.scanner.position_manager:
            await update.message.reply_text("⚠️ PositionManager mevcut değil")
            return

        # Normalize symbol
        raw = context.args[0].upper().replace(":USDT", "").replace("USDT", "")
        pair = f"{raw}/USDT" if "/" not in raw else raw

        # Fetch latest active signal from DB
        db = getattr(self.scanner, "db", None)
        if not db or not db.is_connected:
            await update.message.reply_text("⚠️ DB bağlantısı yok")
            return

        try:
            row = await db.fetch_one(
                """SELECT entry_price, stop_loss, take_profit, direction, strategy_name
                   FROM tracked_signals
                   WHERE pair = $1 AND status IN ('active', 'signal')
                   ORDER BY signal_time DESC LIMIT 1""",
                pair,
            )
        except Exception as e:
            await update.message.reply_text(f"⚠️ DB sorgu hatası: {e}")
            return

        if not row:
            await update.message.reply_text(
                f"❌ {pair} için aktif sinyal bulunamadı"
            )
            return

        entry = float(row["entry_price"])
        sl = float(row["stop_loss"])
        tp_list = row["take_profit"]
        if isinstance(tp_list, str):
            import json as _json
            tp_list = _json.loads(tp_list)
        # 3-TP system: TP_final is always last element (was tp_list[1] in 2-TP)
        tp1 = float(tp_list[0]) if tp_list and len(tp_list) >= 1 else None
        tp_mid = float(tp_list[1]) if tp_list and len(tp_list) >= 3 else None  # 3-TP only
        tp2 = float(tp_list[-1]) if tp_list and len(tp_list) >= 1 else None  # = tp_final
        direction = row["direction"]

        # Fetch exchange position to get actual amount
        try:
            positions = await self.scanner.exchange.get_open_positions(pair)
            if not positions:
                await update.message.reply_text(
                    f"❌ {pair} için exchange'de açık pozisyon bulunamadı"
                )
                return
            pos = positions[0]
            amount = pos.amount
        except Exception as e:
            await update.message.reply_text(f"⚠️ Pozisyon alınamadı: {e}")
            return

        # Register with PositionManager — Phase 0 will place SL + TP1 plan orders
        self.scanner.position_manager.register_trade(
            symbol=pair,
            tp1=tp1,
            tp2=tp2,
            tp_mid=tp_mid,    # 3-TP: 1.5R intermediate (None for legacy 2-TP signals)
            tp_final=tp2,     # 3-TP: same as tp2 (last element)
            original_amount=amount,
            initial_sl=sl,
            sl_order_id="",  # Empty → Phase 0 will place
            tp1_order_id="",  # Empty → Phase 0 will place
            entry_price=entry,
            direction=direction,
        )

        def _fmt(p):
            if p is None:
                return "-"
            if p < 0.001:
                return f"${p:.8f}"
            if p < 0.01:
                return f"${p:.6f}"
            if p < 1:
                return f"${p:.5f}"
            if p < 100:
                return f"${p:.4f}"
            return f"${p:.2f}"
        # 3-TP gösterimi (tp_mid varsa 3 satır, yoksa eski 2-TP)
        tp_lines = f"TP1: {_fmt(tp1)} (0.8R, 1/3 kapat)\n"
        if tp_mid is not None:
            tp_lines += f"TP_mid: {_fmt(tp_mid)} (1.5R, 1/3 daha kapat)\n"
            tp_lines += f"TP_final: {_fmt(tp2)} (kalan 1/3)\n"
        else:
            tp_lines += f"TP2: {_fmt(tp2)}\n"
        msg = (
            f"✅ <b>Pozisyon takibe alındı</b>\n\n"
            f"Pair: {pair}\n"
            f"Yön: {direction.upper()}\n"
            f"Giriş: {_fmt(entry)}\n"
            f"Miktar: {amount:.4f}\n"
            f"SL: {_fmt(sl)}\n"
            f"{tp_lines}\n"
            f"⏳ Bir sonraki cycle'da SL + TP1 plan order'ları atılacak"
        )
        await update.message.reply_text(msg, parse_mode="HTML")

    async def _cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self._cmd_start(update, context)

    # --- Callback Query Handler ---

    async def _handle_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Route inline keyboard button presses."""
        if not self._is_authorized(update):
            return
        query = update.callback_query
        await query.answer()

        data = query.data

        try:
            if data.startswith("approve_"):
                await self._cb_approve(query, data)
            elif data.startswith("reject_"):
                await self._cb_reject(query, data)
            elif data.startswith("lev_"):
                await self._cb_leverage(query, data)
            elif data.startswith("amt_"):
                await self._cb_amount(query, data)
            elif data.startswith("back_lev_"):
                await self._cb_back_leverage(query, data)
            elif data.startswith("exec_"):
                await self._cb_execute(query, data)
            elif data.startswith("cancel_"):
                await self._cb_cancel(query, data)
            elif data.startswith("azr_"):
                await self._cb_analyze_refresh(query, data)
            elif data.startswith("az_"):
                await self._cb_analyze_pair(query, data)
            elif data.startswith("closepos_"):
                await self._cb_close_position(query, data)
            elif data.startswith("detail_"):
                await self._cb_detail_analyze(query, data)
            else:
                logger.warning("Unknown callback: %s", data)
        except Exception as e:
            logger.error("Callback error: %s — %s", data, e)
            await query.edit_message_text(f"\u274c Hata: {e}")

    async def _cb_approve(self, query, data: str) -> None:
        """Handle signal approval → show leverage keyboard."""
        # Format: approve_{pair}_{direction} or approve_{pair}_{direction}_s{N}
        parts = data.split("_")
        # parts[0] = "approve", parts[1] = pair, parts[2] = direction, parts[3]? = "sN"
        pair = parts[1]
        direction = parts[2]
        setup_suffix = parts[3] if len(parts) > 3 else ""

        key = f"{pair}_{direction}"
        if setup_suffix:
            key = f"{pair}_{direction}_{setup_suffix}"

        ps = self.approval_handler.handle_approve_by_key(key)
        if not ps:
            # Fallback: try without suffix (backward compat)
            ps = self.approval_handler.handle_approve(pair, direction)
        if not ps:
            await query.edit_message_text("\u23f3 Sinyal s\u00fcresi dolmu\u015f.")
            return

        keyboard = format_leverage_keyboard(pair, direction)
        await query.edit_message_text(
            f"\u2705 <b>{pair} {direction.upper()}</b> onaylandi!\n\n"
            f"Leverage se\u00e7in:",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _cb_reject(self, query, data: str) -> None:
        """Handle signal rejection."""
        parts = data.split("_")
        pair = parts[1]
        direction = parts[2]
        setup_suffix = parts[3] if len(parts) > 3 else ""

        key = f"{pair}_{direction}"
        if setup_suffix:
            key = f"{pair}_{direction}_{setup_suffix}"

        self.approval_handler.handle_reject_by_key(key)
        await query.edit_message_text(
            f"\u274c <b>{pair} {direction.upper()}</b> reddedildi.",
            parse_mode="HTML",
        )

    async def _cb_leverage(self, query, data: str) -> None:
        """Handle leverage selection → show amount keyboard."""
        # Format: lev_{leverage}_{pair}_{direction}
        parts = data.split("_")
        leverage = int(parts[1])
        pair = parts[2]
        direction = parts[3]

        ps = self.approval_handler.handle_leverage(pair, direction, leverage)
        if not ps:
            await query.edit_message_text("\u23f3 Sinyal süresi dolmuş.")
            return

        keyboard = format_amount_keyboard(pair, direction, leverage)
        await query.edit_message_text(
            f"\U0001f4b0 <b>{pair} {direction.upper()}</b> | {leverage}x\n\n"
            f"Bakiyenin yüzde kaçını kullanmak istiyorsunuz?",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _cb_amount(self, query, data: str) -> None:
        """Handle amount selection → show confirmation."""
        # Format: amt_{pct}_{leverage}_{pair}_{direction}
        parts = data.split("_")
        amount_pct = int(parts[1])
        leverage = int(parts[2])
        pair = parts[3]
        direction = parts[4]

        ps = self.approval_handler.handle_amount(pair, direction, amount_pct)
        if not ps:
            await query.edit_message_text("\u23f3 Sinyal süresi dolmuş.")
            return

        # Get balance for confirmation display
        balance = 0.0
        if self.exchange:
            try:
                bal = await self.exchange.get_balance()
                balance = bal.get("free", 0)
            except Exception:
                pass

        message, keyboard = format_confirmation(
            ps.signal, leverage, amount_pct, balance
        )
        await query.edit_message_text(
            message, parse_mode="HTML", reply_markup=keyboard
        )

    async def _cb_back_leverage(self, query, data: str) -> None:
        """Handle back button → return to leverage selection."""
        # Format: back_lev_{pair}_{direction}
        parts = data.split("_")
        pair = parts[2]
        direction = parts[3]

        ps = self.approval_handler.handle_back_to_leverage(pair, direction)
        if not ps:
            await query.edit_message_text("\u23f3 Sinyal süresi dolmuş.")
            return

        keyboard = format_leverage_keyboard(pair, direction)
        await query.edit_message_text(
            f"\u2705 <b>{pair} {direction.upper()}</b>\n\nLeverage seçin:",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _cb_execute(self, query, data: str) -> None:
        """Handle GONDER button → execute the trade."""
        # Format: exec_{leverage}_{amount_pct}_{pair}_{direction}
        parts = data.split("_")
        pair = parts[3]
        direction = parts[4]

        # Get balance
        balance = 0.0
        if self.exchange:
            try:
                bal = await self.exchange.get_balance()
                balance = bal.get("free", 0)
            except Exception:
                pass

        await query.edit_message_text(
            f"\U0001f680 <b>{pair} {direction.upper()}</b> işlem gönderiliyor...",
            parse_mode="HTML",
        )

        result = await self.approval_handler.handle_execute(pair, direction, balance)

        if result and result.get("success"):
            await query.edit_message_text(
                f"\u2705 <b>İşlem Gönderildi!</b>\n\n"
                f"Pair: {pair}\n"
                f"Yon: {direction.upper()}\n"
                f"Leverage: {result.get('leverage', 1)}x\n"
                f"Miktar: %{result.get('amount_pct', 0)}\n"
                f"Order ID: {result.get('order_id', '-')}",
                parse_mode="HTML",
            )
        else:
            error = result.get("error", "Bilinmeyen hata") if result else "Sinyal bulunamadi"
            await query.edit_message_text(
                f"\u274c <b>İşlem Başarısız</b>\n\n{error}",
                parse_mode="HTML",
            )

    async def _cb_cancel(self, query, data: str) -> None:
        """Handle IPTAL button at any step."""
        parts = data.split("_", 2)
        pair = parts[1]
        direction = parts[2]

        self.approval_handler.handle_cancel(pair, direction)
        await query.edit_message_text(
            f"\u274c <b>{pair} {direction.upper()}</b> iptal edildi.",
            parse_mode="HTML",
        )

    async def _cb_analyze_pair(self, query, data: str) -> None:
        """Handle pair selection from analyze keyboard → run analysis directly."""
        pair = data[3:]  # strip "az_"
        await self._run_analyze(query.message, pair)

    async def _cb_analyze_refresh(self, query, data: str) -> None:
        """Handle YENILE button → re-run analysis."""
        # data format: azr_{pair}
        pair = data[4:]  # strip "azr_"

        await query.edit_message_text(
            f"\U0001f504 <b>{pair}</b> yeniden analiz ediliyor...",
            parse_mode="HTML",
        )

        await self._run_analyze(query.message, pair)

    async def _cb_close_position(self, query, data: str) -> None:
        """Handle position close confirmation."""
        if data == "closepos_cancel":
            await query.edit_message_text("\u274c Pozisyon kapatma iptal edildi.")
            return

        pair = data.replace("closepos_", "")

        if not self.exchange:
            await query.edit_message_text("\u274c Exchange bağlı değil.")
            return

        try:
            result = await self.exchange.close_position(pair)
            if result.status != "failed":
                await query.edit_message_text(
                    f"\u2705 <b>{pair}</b> pozisyonu kapatıldı.\n"
                    f"Fiyat: {result.price:.4f}",
                    parse_mode="HTML",
                )
            else:
                await query.edit_message_text(f"\u274c Pozisyon kapatılamadı: {result.raw}")
        except Exception as e:
            await query.edit_message_text(f"\u274c Hata: {e}")

    async def _cb_detail_analyze(self, query, data: str) -> None:
        """Handle 'Detaylı Analiz' button — show the signal's existing AI analysis."""
        # data format: detail_PAIR_DIRECTION_TF
        parts = data.split("_")
        if len(parts) < 3:
            return
        pair = parts[1]
        direction = parts[2]
        if "/" not in pair:
            pair = pair + "/USDT"

        # Look up signal from approval handler
        key = f"{pair}_{direction}"
        ps = self.approval_handler._pending.get(key) if self.approval_handler else None

        if ps and ps.signal and ps.signal.ai_analysis:
            ai = ps.signal.ai_analysis
            sig = ps.signal

            analysis_text = ai.get("analysis", "")
            risk_text = ai.get("risk_assessment", "")
            key_levels = ai.get("key_levels", [])
            red_flags = ai.get("red_flags", [])

            lines = [
                f"\U0001f50d <b>{pair} Detaylı Analiz</b>",
                f"",
            ]

            if analysis_text:
                lines.append(f"\U0001f4ac <b>AI Analizi:</b>")
                lines.append(f"<i>{analysis_text}</i>")
                lines.append("")

            if risk_text:
                lines.append(f"\u26a0\ufe0f <b>Risk Değerlendirmesi:</b>")
                lines.append(f"<i>{risk_text}</i>")
                lines.append("")

            if key_levels:
                lines.append(f"\U0001f4cd <b>Önemli Seviyeler:</b>")
                for lv in key_levels[:5]:
                    if isinstance(lv, dict):
                        lines.append(f"  \u2022 {lv.get('label', '')}: {lv.get('price', '')}")
                    else:
                        lines.append(f"  \u2022 {lv}")
                lines.append("")

            if red_flags:
                lines.append(f"\U0001f6a9 <b>Dikkat Edilmesi Gerekenler:</b>")
                for flag in red_flags[:5]:
                    lines.append(f"  \u2022 {flag}")
                lines.append("")

            msg = "\n".join(lines)
            await query.message.reply_text(msg, parse_mode="HTML")
        else:
            # Fallback: run fresh analyze if signal not found in pending
            await self._run_analyze(query.message, pair)
