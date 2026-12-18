// Registers Contraparte's operations with the agent runtime. Each wraps a method of the
// page object (js/app.mjs), the same one the page's own forms call.
import { App } from "./js/app.mjs";

class SiteActions {
  static registerActions(actions) {
    actions.register(SiteActions.getSourcesAction());
    actions.register(SiteActions.screenPartyAction());
    actions.register(SiteActions.readUploadedCfdiAction());
    actions.register(SiteActions.screenUploadedBatchAction());
  }

  static getSourcesAction() {
    return {
      name: "get_sources",
      description: "Lee qué listas consulta este sitio (SAT art. 69 y 69-B, OFAC SDN, ONU), sus fechas de actualización, cuántos registros tiene cada una, cómo se decide el semáforo, la precisión medida y lo que el sitio no puede hacer. Llámala antes de responder sobre fuentes, fechas, método o alcance.",
      effect: "read",
      inputSchema: { type: "object", properties: {}, additionalProperties: false },
      execute: () => App.page.getSources(),
    };
  }

  static screenPartyAction() {
    return {
      name: "screen_party",
      description: "Revisa a una empresa o persona contra todas las listas y muestra el resultado en la página. Pasa el nombre tal como lo dio el visitante y, si los dio, el RFC o la CURP (nunca los inventes). Devuelve el semáforo (ROJO, AMARILLO, VERDE), notas y hallazgos con lista, nivel (confirmada, posible, informativa, descartada), similitud y motivo. Para revisar a varias partes, llámala una vez por parte.",
      // "write": it replaces the result panel on the page; it changes nothing else.
      effect: "write",
      inputSchema: {
        type: "object",
        additionalProperties: false,
        properties: {
          name: { type: "string", maxLength: 200, description: "Nombre o razón social, como lo escribió el visitante." },
          rfc: { type: "string", maxLength: 16, description: "RFC si el visitante lo dio; si no, omítelo." },
          curp: { type: "string", maxLength: 20, description: "CURP si el visitante la dio; si no, omítela." },
          kind: { type: "string", enum: ["moral", "fisica"], description: "moral = empresa, fisica = persona. Omítelo si no está claro." },
        },
      },
      execute: (args) => App.page.screenParty(args),
    };
  }

  static readUploadedCfdiAction() {
    return {
      name: "read_uploaded_cfdi",
      description: "Lee el emisor, el receptor, el folio fiscal (UUID), la fecha y el total del CFDI (XML) que el visitante cargó en la sección «Revisar un CFDI» de la página. Devuelve ok false si no hay ninguno. Después, revisa al emisor con website_screen_party usando su nombre y RFC.",
      effect: "read",
      inputSchema: { type: "object", properties: {}, additionalProperties: false },
      execute: () => App.page.readUploadedCfdi(),
    };
  }

  static screenUploadedBatchAction() {
    return {
      name: "screen_uploaded_batch",
      description: "Revisa todas las filas (hasta 200) del CSV de proveedores que el visitante cargó en la sección «Revisar una lista», muestra la tabla en la página y devuelve el conteo por semáforo y las filas en rojo o amarillo. Devuelve ok false si no hay archivo.",
      effect: "write",
      inputSchema: { type: "object", properties: {}, additionalProperties: false },
      execute: () => App.page.screenUploadedBatch(),
    };
  }
}

export const registerActions = SiteActions.registerActions;
