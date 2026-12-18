// The reads Contraparte shares with other agent sites, through its action bridge.
// They run in a hidden frame on this site's origin, with a fresh engine over the public
// list index. Both return only public list data, so every site may call them.
import { Engine } from "../js/engine.mjs";
import { Page } from "../js/app.mjs";

class BridgeActions {
  static EVERY_SITE = ["*"];
  static DATA = new URL("../data/", import.meta.url);

  static page() {
    if (!BridgeActions._page) {
      const load = async (p) => {
        const r = await fetch(new URL(p, BridgeActions.DATA));
        if (!r.ok) throw new Error(`No se pudo leer ${p} (${r.status})`);
        return r.json();
      };
      BridgeActions._page = new Page(new Engine(load));
    }
    return BridgeActions._page;
  }

  static registerActions(actions) {
    actions.register({
      name: "get_sources",
      description: "Lee qué listas consulta Contraparte (SAT art. 69 y 69-B, OFAC SDN, ONU), sus fechas, cómo decide el semáforo y lo que no puede hacer. Llámala antes de responder sobre fuentes o alcance.",
      effect: "read",
      availability: "bridge",
      callerOrigins: BridgeActions.EVERY_SITE,
      inputSchema: { type: "object", properties: {}, additionalProperties: false },
      execute: () => BridgeActions.page().getSources(),
    });
    actions.register({
      name: "screen_party",
      description: "Revisa a una empresa o persona mexicana o extranjera contra las listas del SAT, OFAC y ONU. Pasa el nombre y, solo si los tienes, el RFC o la CURP. Devuelve el semáforo y los hallazgos con evidencia. No cambia nada.",
      effect: "read",
      availability: "bridge",
      callerOrigins: BridgeActions.EVERY_SITE,
      inputSchema: {
        type: "object",
        additionalProperties: false,
        properties: {
          name: { type: "string", maxLength: 200, description: "Nombre o razón social." },
          rfc: { type: "string", maxLength: 16, description: "RFC, si se conoce." },
          curp: { type: "string", maxLength: 20, description: "CURP, si se conoce." },
          kind: { type: "string", enum: ["moral", "fisica"], description: "moral = empresa, fisica = persona." },
        },
      },
      execute: (args) => BridgeActions.page().screenParty(args),
    });
  }
}

export const registerActions = BridgeActions.registerActions;
