import { useState, useEffect } from "react";
import { Form, Input, Select, Button, Card, message, Space, Switch } from "antd";
import { SaveOutlined } from "@ant-design/icons";
import { useTranslation } from "react-i18next";
import styles from "./index.module.less";

interface TranscriptionConfig {
  enabled: boolean;
  provider: string;
  dashscope_api_key?: string;
  model?: string;
  language?: string;
  enable_wake_word?: boolean;
}

function TranscriptionPage() {
  const { t } = useTranslation();
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [provider, setProvider] = useState<string>("dashscope");

  useEffect(() => {
    loadConfig();
  }, []);

  const loadConfig = async () => {
    setLoading(true);
    try {
      const response = await fetch("/api/console/transcription-config");
      if (response.ok) {
        const config: TranscriptionConfig = await response.json();
        form.setFieldsValue(config);
        setProvider(config.provider || "dashscope");
      }
    } catch (error) {
      console.error("Failed to load transcription config:", error);
      message.error(t("transcription.loadFailed", "加载配置失败"));
    } finally {
      setLoading(false);
    }
  };

  const handleSave = async () => {
    try {
      const values = await form.validateFields();
      setSaving(true);

      const response = await fetch("/api/console/transcription-config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(values),
      });

      if (response.ok) {
        message.success(t("transcription.saveSucess", "保存成功"));
      } else {
        throw new Error("Save failed");
      }
    } catch (error) {
      console.error("Failed to save transcription config:", error);
      message.error(t("transcription.saveFailed", "保存失败"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className={styles.page}>
      <div className={styles.header}>
        <h1 className={styles.title}>
          {t("transcription.title", "语音转录设置")}
        </h1>
        <p className={styles.description}>
          {t(
            "transcription.description",
            "配置语音转录服务，用于WebUI中的实时语音输入"
          )}
        </p>
      </div>

      <Card loading={loading} className={styles.card}>
        <Form
          form={form}
          layout="vertical"
          initialValues={{
            enabled: true,
            provider: "dashscope",
            model: "qwen3-asr-flash-realtime",
            language: "zh",
            enable_wake_word: false,
          }}
        >
          <Form.Item
            label={t("transcription.provider", "服务提供商")}
            name="provider"
            rules={[{ required: true, message: t("transcription.providerRequired", "请选择服务提供商") }]}
          >
            <Select
              onChange={(value) => setProvider(value)}
              options={[
                {
                  label: "DashScope",
                  value: "dashscope",
                },
              ]}
            />
          </Form.Item>

          {provider === "dashscope" && (
            <>
              <Form.Item
                label={t("transcription.apiKey", "API Key")}
                name="dashscope_api_key"
                rules={[
                  {
                    required: true,
                    message: t("transcription.apiKeyRequired", "请输入API Key"),
                  },
                ]}
              >
                <Input.Password
                  placeholder={t(
                    "transcription.apiKeyPlaceholder",
                    "请输入DashScope API Key"
                  )}
                />
              </Form.Item>

              <Form.Item
                label={t("transcription.model", "模型")}
                name="model"
                rules={[{ required: true, message: t("transcription.modelRequired", "请选择模型") }]}
              >
                <Select
                  options={[
                    {
                      label: "qwen3-asr-flash-realtime",
                      value: "qwen3-asr-flash-realtime",
                    },
                  ]}
                />
              </Form.Item>

              <Form.Item
                label={t("transcription.language", "语言")}
                name="language"
                rules={[{ required: true, message: t("transcription.languageRequired", "请选择语言") }]}
              >
                <Select
                  options={[
                    { label: t("transcription.languageZh", "中文"), value: "zh" },
                    { label: t("transcription.languageEn", "英文"), value: "en" },
                  ]}
                />
              </Form.Item>

              <Form.Item
                label={t("transcription.enableWakeWord", "实时语音唤醒")}
                name="enable_wake_word"
                valuePropName="checked"
                tooltip={t(
                  "transcription.wakeWordTooltip",
                  "开启后,后台会持续监听唤醒词,检测到唤醒词后自动开始语音识别"
                )}
              >
                <Switch />
              </Form.Item>
            </>
          )}

          <Form.Item>
            <Space>
              <Button
                type="primary"
                icon={<SaveOutlined />}
                onClick={handleSave}
                loading={saving}
              >
                {t("common.save", "保存")}
              </Button>
            </Space>
          </Form.Item>
        </Form>
      </Card>
    </div>
  );
}

export default TranscriptionPage;
