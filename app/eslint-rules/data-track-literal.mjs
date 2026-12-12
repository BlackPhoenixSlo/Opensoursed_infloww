const isString = (n) => (n?.type === "Literal" && typeof n.value === "string")
  || (n?.type === "ConditionalExpression" && isString(n.consequent) && isString(n.alternate));

const rule = {
  meta: {
    type: "problem",
    docs: { description: "data-track must be a string literal" },
    schema: [],
    messages: { literal: 'data-track must be a string literal, e.g. data-track="send"' },
  },
  create(context) {
    return {
      JSXAttribute(node) {
        if (node.name.type !== "JSXIdentifier" || node.name.name !== "data-track") return;
        const v = node.value;
        if (isString(v) || (v?.type === "JSXExpressionContainer" && isString(v.expression))) return;
        context.report({ node, messageId: "literal" });
      },
    };
  },
};

export default rule;
