import type { OutboxMessage as Msg } from "@/lib/types";

type Block = {
  type: string;
  text?: { text: string };
  fields?: { text: string }[];
  elements?: { text: string }[];
};

function SlackPreview({ body }: { body: Record<string, unknown> }) {
  const blocks = (body.blocks as Block[] | undefined) ?? [];
  return (
    <div className="slack">
      {blocks.map((b, i) => {
        if (b.type === "header") return <div key={i} className="title">{b.text?.text}</div>;
        if (b.type === "section" && b.fields) {
          return (
            <div key={i} className="fields">
              {b.fields.map((f, j) => {
                const [label, ...rest] = f.text.split("\n");
                return (
                  <div key={j}>
                    <div className="note">{label.replaceAll("*", "")}</div>
                    <div>{rest.join(" ")}</div>
                  </div>
                );
              })}
            </div>
          );
        }
        if (b.type === "section") {
          return <div key={i} className="quote">{b.text?.text.replace(/^> /, "")}</div>;
        }
        if (b.type === "context") {
          return (
            <div key={i} className="note" style={{ marginTop: "0.5rem" }}>
              {b.elements?.map((e) => e.text.replaceAll("`", "")).join(" · ")}
            </div>
          );
        }
        return null;
      })}
    </div>
  );
}

export function OutboxMessage({ msg }: { msg: Msg }) {
  return (
    <div className="msg">
      <div className="row-head" style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
        <span className="badge b-dry">{msg.channel}</span>
        <span className="note">{msg.delivered ? "delivered" : "captured (dry run)"}</span>
      </div>
      {msg.channel === "slack" ? (
        <SlackPreview body={msg.body} />
      ) : (
        <pre>{JSON.stringify(msg.body, null, 2)}</pre>
      )}
    </div>
  );
}
