import { Bubble } from "@agentscope-ai/chat";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

type ContentItem = {
  type?: string;
  text?: string;
  image_url?: string;
  file_url?: string;
  file_name?: string;
  file_size?: number;
  data?: Record<string, unknown>;
};

type InputMessage = {
  role?: string;
  type?: string;
  content?: ContentItem[];
};

type RequestCardProps = {
  data: {
    input: InputMessage[];
  };
};

function buildApprovalCards(
  input: InputMessage[],
  confirmedText: string,
  canceledText: string,
) {
  const approvalResponse = [...input].reverse().find(
    (item) => item.type === "mcp_approval_response",
  );
  if (!approvalResponse) {
    return null;
  }

  const approvalData = approvalResponse.content?.find(
    (item) => item.type === "data" && item.data,
  )?.data;
  if (!approvalData) {
    return null;
  }

  const reason = String(approvalData.reason || "").trim();
  const approve = approvalData.approve === true;
  const content = reason || (approve ? confirmedText : canceledText);
  if (!content) {
    return null;
  }

  return [
    {
      code: "Text",
      data: {
        content,
        raw: true,
      },
    },
  ];
}

function buildRegularCards(input: InputMessage[]) {
  const messageInput =
    input.find((item) => item.role === "user" && item.type === "message") ||
    input[0];

  return (messageInput?.content || []).reduce<any[]>((result, item) => {
    if (item.type === "text" && item.text) {
      result.push({
        code: "Text",
        data: {
          content: item.text,
          raw: true,
        },
      });
    }

    if (item.type === "image" && item.image_url) {
      const imageCard = result.find((card) => card.code === "Images");
      if (!imageCard) {
        result.push({
          code: "Images",
          data: [{ url: item.image_url }],
        });
      } else {
        imageCard.data.push({ url: item.image_url });
      }
    }

    if (item.type === "file") {
      const fileCard = result.find((card) => card.code === "Files");
      const file = {
        url: item.file_url,
        name: item.file_name,
        size: item.file_size,
      };
      if (!fileCard) {
        result.push({
          code: "Files",
          data: [file],
        });
      } else {
        fileCard.data.push(file);
      }
    }

    return result;
  }, []);
}

export default function RequestCard(props: RequestCardProps) {
  const { t } = useTranslation();

  const cards = useMemo(() => {
    const approvalCards = buildApprovalCards(
      props.data.input,
      t("chatApprovalRequest.confirmed"),
      t("chatApprovalRequest.canceled"),
    );
    if (approvalCards) {
      return approvalCards;
    }

    return buildRegularCards(props.data.input);
  }, [props.data.input, t]);

  if (!cards.length) {
    return null;
  }

  return <Bubble role="user" cards={cards} />;
}
