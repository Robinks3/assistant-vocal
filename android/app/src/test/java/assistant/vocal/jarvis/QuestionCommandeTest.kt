package assistant.vocal.jarvis

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Commandes qui posent une question avant d'agir (0.58.0). */
class QuestionCommandeTest {

    private val dictionnaire = DictionnaireLocal(
        JSONObject(
            """{"modeles":[
                {"actions":[{"service":"script.turn_on","entity_id":"script.preparer","variables":{"programme":"draps"}}],
                 "reponse":"Je lance ?","question":true},
                {"actions":[],"reponse":"Oui.","apres_question":true},
                {"actions":[],"reponse":"Fait."}],
               "formes":[["je lance des draps",0],["oui",1],["allume la lampe",2]]}""",
        ),
    )

    @Test
    fun `les drapeaux du modele sont lus`() {
        val demande = dictionnaire.chercher("Je lance des draps.")!!.forme
        assertTrue(demande.question)
        assertFalse(demande.apresQuestion)
        assertEquals("draps", demande.actions.getJSONObject(0).getJSONObject("variables").getString("programme"))
        assertTrue(dictionnaire.chercher("Oui !")!!.forme.apresQuestion)
        val ordinaire = dictionnaire.chercher("allume la lampe")!!.forme
        assertFalse(ordinaire.question || ordinaire.apresQuestion)
    }

    @Test
    fun `oui ne vaut que juste apres la question`() {
        assertFalse(QuestionCommande.valable(0L, 5_000L))
        assertTrue(QuestionCommande.valable(5_000L, 5_000L))
        assertTrue(QuestionCommande.valable(5_000L, 5_000L + QuestionCommande.VALIDITE_MS))
        assertFalse(QuestionCommande.valable(5_000L, 5_001L + QuestionCommande.VALIDITE_MS))
    }
}
