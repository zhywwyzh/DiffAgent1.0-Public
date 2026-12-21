import { useState, useEffect } from "react";
import {
  Form,
  InputNumber,
  Button,
  Card,
  Switch,
  message,
} from "@agentscope-ai/design";
import { useTranslation } from "react-i18next";
import api from "../../../api";
import styles from "./index.module.less";
import type { AgentsRunningConfig } from "../../../api/types";

function AgentConfigPage() {
  const { t } = useTranslation();
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadedConfig, setLoadedConfig] = useState<AgentsRunningConfig | null>(
    null,
  );

  useEffect(() => {
    fetchConfig();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const fetchConfig = async () => {
    setLoading(true);
    setError(null);
    try {
      const config = await api.getAgentRunningConfig();
      setLoadedConfig(config);
      form.setFieldsValue({
        plan_max_steps: config.plan_max_steps,
        plan_review_enabled: config.plan_review_enabled ?? false,
        enable_safe_reasoning: config.enable_safe_reasoning ?? false,
        max_iters: config.max_iters,
        max_input_length: config.max_input_length,
      });
    } catch (err) {
      const errMsg =
        err instanceof Error ? err.message : t("agentConfig.loadFailed");
      setError(errMsg);
    } finally {
      setLoading(false);
    }
  };

  const handleSave = async () => {
    try {
      const values = await form.validateFields();
      const payload: AgentsRunningConfig = {
        interaction_mode: loadedConfig?.interaction_mode || "direct",
        plan_confirm_channels: loadedConfig?.plan_confirm_channels || [
          "console",
        ],
        ...values,
      };
      setSaving(true);
      const savedConfig = await api.updateAgentRunningConfig(payload);
      setLoadedConfig(savedConfig);
      form.setFieldsValue({
        plan_max_steps: savedConfig.plan_max_steps,
        plan_review_enabled: savedConfig.plan_review_enabled ?? false,
        enable_safe_reasoning: savedConfig.enable_safe_reasoning ?? false,
        max_iters: savedConfig.max_iters,
        max_input_length: savedConfig.max_input_length,
      });
      message.success(t("agentConfig.saveSuccess"));
    } catch (err) {
      if (err instanceof Error && "errorFields" in err) {
        return;
      }
      const errMsg =
        err instanceof Error ? err.message : t("agentConfig.saveFailed");
      message.error(errMsg);
    } finally {
      setSaving(false);
    }
  };

  const handleReset = () => {
    fetchConfig();
  };

  return (
    <div className={styles.page}>
      {loading && (
        <div className={styles.centerState}>
          <span className={styles.stateText}>{t("common.loading")}</span>
        </div>
      )}

      {error && !loading && (
        <div className={styles.centerState}>
          <span className={styles.stateTextError}>{error}</span>
          <Button size="small" onClick={fetchConfig} style={{ marginTop: 12 }}>
            {t("environments.retry")}
          </Button>
        </div>
      )}

      <div style={{ display: loading || error ? "none" : "block" }}>
        <div className={styles.header}>
          <div>
            <h1 className={styles.title}>{t("agentConfig.title")}</h1>
            <p className={styles.description}>{t("agentConfig.description")}</p>
          </div>
        </div>

        <Card className={styles.formCard}>
          <Form form={form} layout="vertical" className={styles.form}>
            <div className={styles.notice}>
              {t("agentConfig.planConfirmNotice")}
            </div>

            <Form.Item
              label={t("agentConfig.planMaxSteps")}
              name="plan_max_steps"
              rules={[
                {
                  required: true,
                  message: t("agentConfig.planMaxStepsRequired"),
                },
                {
                  type: "number",
                  min: 1,
                  max: 20,
                  message: t("agentConfig.planMaxStepsRange"),
                },
              ]}
              tooltip={t("agentConfig.planMaxStepsTooltip")}
            >
              <InputNumber
                style={{ width: "100%" }}
                min={1}
                max={20}
                placeholder={t("agentConfig.planMaxStepsPlaceholder")}
              />
            </Form.Item>

            <Form.Item
              label={t("agentConfig.planReviewEnabled")}
              name="plan_review_enabled"
              valuePropName="checked"
              tooltip={t("agentConfig.planReviewEnabledTooltip")}
              extra={t("agentConfig.planReviewEnabledExtra")}
            >
              <Switch />
            </Form.Item>

            <Form.Item
              label={t("agentConfig.safeReasoningEnabled")}
              name="enable_safe_reasoning"
              valuePropName="checked"
              tooltip={t("agentConfig.safeReasoningEnabledTooltip")}
            >
              <Switch />
            </Form.Item>

            <Form.Item
              label={t("agentConfig.maxIters")}
              name="max_iters"
              rules={[
                { required: true, message: t("agentConfig.maxItersRequired") },
                {
                  type: "number",
                  min: 1,
                  message: t("agentConfig.maxItersMin"),
                },
              ]}
              tooltip={t("agentConfig.maxItersTooltip")}
            >
              <InputNumber
                style={{ width: "100%" }}
                min={1}
                placeholder={t("agentConfig.maxItersPlaceholder")}
              />
            </Form.Item>

            <Form.Item
              label={t("agentConfig.maxInputLength")}
              name="max_input_length"
              rules={[
                {
                  required: true,
                  message: t("agentConfig.maxInputLengthRequired"),
                },
                {
                  type: "number",
                  min: 1000,
                  message: t("agentConfig.maxInputLengthMin"),
                },
              ]}
              tooltip={t("agentConfig.maxInputLengthTooltip")}
            >
              <InputNumber
                style={{ width: "100%" }}
                min={1000}
                step={1024}
                placeholder={t("agentConfig.maxInputLengthPlaceholder")}
              />
            </Form.Item>

            <Form.Item className={styles.buttonGroup}>
              <Button
                onClick={handleReset}
                disabled={saving}
                style={{ marginRight: 8 }}
              >
                {t("common.reset")}
              </Button>
              <Button type="primary" onClick={handleSave} loading={saving}>
                {t("common.save")}
              </Button>
            </Form.Item>
          </Form>
        </Card>
      </div>
    </div>
  );
}

export default AgentConfigPage;
