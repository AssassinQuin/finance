"""统一日志测试：RichHandler 单点装配 + LogContext 键值渲染 + 级别统一。"""

import logging

from fcli.utils.logger import LogContext, quote_logger


class TestContextRendering:
    def test_context_renders_as_kv_in_message(self, caplog):
        """LogContext 渲染为 message 尾部 key=value，不再是 JSON 行/位置参数。"""
        with caplog.at_level(logging.INFO, logger="fcli.quote"):
            quote_logger.info(
                "Quote fetched",
                context=LogContext(operation="fetch_quote", code="007605", source="etf88"),
            )
        msg = caplog.records[-1].getMessage()
        assert msg.startswith("Quote fetched")
        assert "code=007605" in msg
        assert "source=etf88" in msg


class TestSingleSink:
    def test_named_loggers_propagate_to_root(self, caplog):
        """所有命名 logger 传播到 root 单 sink（无每-logger handler）。"""
        with caplog.at_level(logging.INFO, logger="fcli.quote"):
            quote_logger.info("hello")
        assert caplog.records[-1].name == "fcli.quote"
        assert not logging.getLogger("fcli.quote").handlers  # 不再自挂 handler


class TestLevelFromConfig:
    def test_debug_filtered_at_info_level(self, caplog):
        with caplog.at_level(logging.INFO, logger="fcli.quote"):
            quote_logger.debug("should not appear")
        assert not [r for r in caplog.records if "should not appear" in r.getMessage()]
