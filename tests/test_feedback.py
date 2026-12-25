"""Módulo de contacto: usuario -> administrador, y respuesta del administrador por «reply»."""
import unittest

from tests.harness import buttons_of, flatten
from tests.test_flow import ADMIN, U, FlowBase


class Feedback(FlowBase):
    async def write(self, uid=U, cat="f:c:b", text="La búsqueda se queda colgada con 'ubuntu'"):
        h = self.h
        await h.say(uid, "/contacto")
        await h.press(uid, cat)
        await h.say(uid, text)

    async def test_full_conversation(self):
        h = self.h
        await h.say(U, "/contacto")
        self.assertIn("Contactar con el administrador", h.last_text(U))
        cbs = [b.get("callback_data") for b in buttons_of(h.last(U))]
        self.assertEqual([c for c in cbs if c and c.startswith("f:c:")], ["f:c:s", "f:c:b", "f:c:q", "f:c:o"])
        self.assertIn("support.torbox.app", h.last_text(U))  # problemas de TorBox -> soporte web
        await h.press(U, "f:c:b")
        self.assertIn("Problema", h.last_text(U))
        self.assertIn("escribe tu mensaje", h.last_text(U))

        await h.say(U, "La búsqueda se queda colgada con 'ubuntu'")
        # el usuario recibe confirmación
        self.assertIn("Mensaje enviado", h.last_text(U))
        # el administrador recibe una tarjeta con quién es y qué dice
        card = h.last_text(ADMIN)
        self.assertIn("Nuevo mensaje #1", card)
        self.assertIn("La búsqueda se queda colgada", card)
        self.assertIn(str(U), card)
        self.assertIn("Problema", card)
        self.assertIn("Responde a este mensaje", card)
        card_id = h.last_sent_id(ADMIN)
        self.assertEqual(h.db.feedback_for_msg(card_id)["user_id"], U)
        self.assertEqual(h.db.feedback_counts()["unanswered"], 1)

        # el administrador responde con «reply» a la tarjeta -> le llega al usuario
        await h.say(ADMIN, "Gracias, ya lo he arreglado. Prueba otra vez.", reply_to=card_id)
        out = h.last_text(U)
        self.assertIn("Respuesta del administrador", out)
        self.assertIn("ya lo he arreglado", out)
        self.assertNotIn("La búsqueda se queda colgada", out)  # el bot no guarda el texto, así que no lo cita
        self.assertIn("f:re", [b.get("callback_data") for b in buttons_of(h.last(U))])
        self.assertIn("setMessageReaction", h.names())  # confirmación 👍 al admin
        self.assertEqual(h.db.feedback_counts()["unanswered"], 0)

        # el usuario puede contestar y vuelve a llegar al administrador
        await h.press(U, "f:re")
        await h.say(U, "Perfecto, funciona")
        self.assertIn("Respuesta", h.last_text(ADMIN))
        self.assertIn("Perfecto, funciona", h.last_text(ADMIN))
        # una respuesta del usuario no cuenta como mensaje nuevo sin responder
        self.assertEqual(h.db.feedback_counts()["unanswered"], 0)

    async def test_reply_still_works_after_restart(self):
        h = self.h
        await self.write()
        card_id = h.last_sent_id(ADMIN)
        h.ctx.state.__init__()  # «reinicio»: se pierde toda la memoria; el vínculo está en la base de datos
        await h.say(ADMIN, "Respuesta tras reinicio", reply_to=card_id)
        self.assertIn("Respuesta tras reinicio", h.last_text(U))

    async def test_admin_reply_to_something_else_is_not_forwarded(self):
        h = self.h
        await self.write()
        n = len([c for c in h.tg.calls if c[1].get("chat_id") == U])
        await h.say(ADMIN, "/stats", reply_to=h.last_sent_id(ADMIN))  # un comando no se reenvía
        await h.say(ADMIN, "texto", reply_to=999999)  # reply a otro mensaje cualquiera
        self.assertEqual(len([c for c in h.tg.calls if c[1].get("chat_id") == U]), n)

    async def test_attachments_both_ways(self):
        h = self.h
        await h.say(U, "/contacto")
        await h.press(U, "f:c:b")
        await h.send_photo(U, caption="Mira esta captura")
        texts = [flatten(p.get("rich_message")) for n, p in h.tg.calls if n == "sendRichMessage" and p.get("chat_id") == ADMIN]
        self.assertIn("Mira esta captura", texts[-1])
        self.assertIn("Adjunto: foto", texts[-1])
        copies = [p for n, p in h.tg.calls if n == "copyMessage" and p["chat_id"] == ADMIN]
        self.assertEqual(len(copies), 1)
        copied_id = h.last_sent_id(ADMIN)
        # se puede responder tanto a la tarjeta como a la foto copiada
        await h.say(ADMIN, "Recibida, gracias", reply_to=copied_id)
        self.assertIn("Recibida, gracias", h.last_text(U))
        # el administrador responde con una foto: cabecera + copia
        await h.send_photo(ADMIN, caption="Así se hace", reply_to=copied_id)
        self.assertIn("Así se hace", h.last_text(U))
        self.assertTrue([p for n, p in h.tg.calls if n == "copyMessage" and p["chat_id"] == U])
        # solo una foto sin texto también vale
        await h.say(U, "/contacto")
        await h.press(U, "f:c:o")
        await h.send_photo(U)
        self.assertIn("Mensaje enviado", h.last_text(U))

    async def test_limits_ban_and_unban(self):
        h = self.h
        for k in range(5):
            await self.write(text=f"mensaje {k}")
        self.assertEqual(h.db.feedback_counts()["total"], 5)
        await h.say(U, "/contacto")
        self.assertIn("5 mensajes en la última hora", h.last_text(U))
        await h.press(U, "m:fb")
        self.assertIn("5 mensajes", h.last_text(U))
        self.assertEqual(h.db.feedback_counts()["total"], 5)

        # el administrador bloquea a otro usuario desde la tarjeta
        await self.write(uid=300, text="spam")
        await h.press(ADMIN, "f:ban:300")
        await h.say(300, "/contacto")
        self.assertIn("desactivado el contacto", h.last_text(300))
        await h.press(ADMIN, "x:fb")
        self.assertIn("Desbloquear 300", flatten(h.last(ADMIN)))
        await h.press(ADMIN, "f:unban:300")
        await h.say(300, "/contacto")
        self.assertIn("Contactar con el administrador", h.last_text(300))
        # un usuario normal no puede usar los botones del administrador
        await h.press(U, "f:ban:300")
        self.assertFalse(h.db.feedback_banned(300))
        await h.press(U, "x:fb")
        self.assertNotIn("Mensajes de usuarios", h.last_text(U))

    async def test_state_edge_cases(self):
        h = self.h
        # el administrador no se escribe a sí mismo
        await h.say(ADMIN, "/contacto")
        self.assertIn("administrador de este bot", h.last_text(ADMIN))
        # sin administrador configurado, no está disponible
        h.ctx.owner_id = 0
        await h.say(U, "/contacto")
        self.assertIn("no está disponible", h.last_text(U))
        h.ctx.owner_id = ADMIN
        # cancelar, y un comando sale del modo «escribir mensaje»
        await h.say(U, "/contacto")
        await h.press(U, "f:c:s")
        await h.press(U, "m:fb")
        self.assertIsNone(h.ctx.state.pending(U))
        await h.press(U, "f:c:s")
        await h.say(U, "/start")
        self.assertIsNone(h.ctx.state.pending(U))
        self.assertEqual(h.db.feedback_counts()["total"], 0)
        # mensaje larguísimo: se recorta
        await h.say(U, "/contacto")
        await h.press(U, "f:c:s")
        await h.say(U, "x" * 5000)
        self.assertLessEqual(len(h.last_text(ADMIN)), 4000)
        self.assertEqual(h.errors, [])

    async def test_delivery_failures(self):
        h = self.h
        # el administrador aún no ha abierto el bot / lo bloqueó: el usuario lo sabe y no queda basura
        h.tg.blocked.add(ADMIN)
        await self.write()
        self.assertIn("No he podido entregar", h.last_text(U))
        self.assertEqual(h.db.feedback_counts()["total"], 0)
        self.h.errors.clear()
        h.tg.blocked.discard(ADMIN)
        # el usuario bloqueó el bot y el administrador responde
        await self.write()
        card_id = h.last_sent_id(ADMIN)
        h.tg.blocked.add(U)
        await h.say(ADMIN, "¿Sigues ahí?", reply_to=card_id)
        self.assertIn("ha bloqueado el bot", h.last_text(ADMIN))
        self.assertEqual(h.db.feedback_counts()["unanswered"], 1)
        self.h.errors.clear()

    async def test_admin_panel_lists_messages(self):
        h = self.h
        await self.write(text="Idea: modo oscuro")
        await h.say(ADMIN, "/admin")
        self.assertIn("Mensajes sin responder", h.last_text(ADMIN))
        await h.press(ADMIN, "x:fb")
        txt = h.last_text(ADMIN)
        self.assertIn("🆕", txt)
        self.assertNotIn("Idea: modo oscuro", txt)  # el texto no se guarda: solo quién y cuándo
        self.assertIn("Idea: modo oscuro", str(h.tg.calls))  # pero el admin lo recibió en su momento
        card_id = h.db._one("select admin_msg_id from feedback_msgs")[0]
        await h.say(ADMIN, "Anotado", reply_to=card_id)
        await h.press(ADMIN, "x:fb")
        self.assertIn("✅", h.last_text(ADMIN))


if __name__ == "__main__":
    unittest.main()
