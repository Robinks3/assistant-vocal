package assistant.vocal.jarvis

/**
 * Commande du dictionnaire qui pose une question avant d'agir (0.58.0, clés `question` et `apres_question` de
 * commandes.yaml). Logique pure, testée sur la machine (QuestionCommandeTest).
 */
object QuestionCommande {
    /** Au-delà, « oui » ne répond plus à la question : la demande a pu être oubliée. */
    const val VALIDITE_MS = 60_000L

    fun valable(questionLe: Long, maintenant: Long): Boolean = questionLe > 0L && maintenant - questionLe in 0..VALIDITE_MS
}
