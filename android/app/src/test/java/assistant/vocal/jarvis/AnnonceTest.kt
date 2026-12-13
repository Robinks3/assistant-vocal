package assistant.vocal.jarvis

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Annonces de Home Assistant (0.57.0) : lecture du message, doublons, durée d'affichage. */
class AnnonceTest {

    private fun message(id: String = "a1", texte: String = "Le sèche-linge a fini.") =
        JSONObject().put("etat", "annonce").put("id", id).put("titre", "Sèche-linge").put("texte", texte)
            .put("heure", "14:05").put("voix", true).put("duree_s", 3600)

    private fun annonce(id: String, recueLe: Long = 0L, dureeMs: Long = 10_000L) =
        Annonce(id, "", "Texte $id", "", true, dureeMs, recueLe)

    @Test
    fun `le message du serveur est lu`() {
        val a = Annonce.lire(message(), 500L)!!
        assertEquals("14:05  Le sèche-linge a fini.", a.ligne)
        assertTrue(a.voix)
        assertTrue(a.visible(500L + 3_599_000L))
        assertFalse(a.visible(500L + 3_600_000L))
    }

    @Test
    fun `sans identifiant ou sans texte, rien`() {
        assertNull(Annonce.lire(message(id = ""), 0L))
        assertNull(Annonce.lire(message(texte = "  "), 0L))
    }

    @Test
    fun `sans le champ voix l'annonce reste muette`() {
        assertFalse(Annonce.lire(message().apply { remove("voix") }, 0L)!!.voix)
    }

    @Test
    fun `une duree absurde est bornee`() {
        assertEquals(60_000L, Annonce.lire(message().put("duree_s", -5), 0L)!!.dureeMs)
        assertEquals(86_400_000L, Annonce.lire(message().put("duree_s", 9_999_999), 0L)!!.dureeMs)
    }

    @Test
    fun `la meme annonce recue deux fois ne compte qu'une fois`() {
        val liste = Annonce.ajouter(emptyList(), annonce("a"), 0L)!!
        assertNull(Annonce.ajouter(liste, annonce("a", recueLe = 50L), 50L))
    }

    @Test
    fun `les plus recentes d'abord, trois au plus, sans les perimees`() {
        var liste = listOf(annonce("vieille", dureeMs = 100L))
        for (id in listOf("a", "b", "c", "d")) liste = Annonce.ajouter(liste, annonce(id, recueLe = 200L), 200L)!!
        assertEquals(listOf("d", "c", "b"), liste.map { it.id })
        assertEquals("Texte d\nTexte c\nTexte b", Annonce.affichage(liste, 300L))
        assertEquals("", Annonce.affichage(liste, 20_000L))
    }
}
