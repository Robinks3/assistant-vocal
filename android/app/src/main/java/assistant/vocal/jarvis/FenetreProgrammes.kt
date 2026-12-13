package assistant.vocal.jarvis

import android.app.Activity
import android.app.Dialog
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.os.Build
import android.util.TypedValue
import android.view.Gravity
import android.view.Window
import android.view.WindowInsets
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/**
 * Fenêtre de choix d'un programme (0.60.0), ouverte à la voix (« j'ai du linge à sécher »). Un toucher sur un programme
 * l'envoie au script de la machine, qui refait tous ses contrôles. La fenêtre se ferme seule après [DUREE_MS].
 */
internal class FenetreProgrammes(private val ctx: Activity, private val p: ProgrammesMachine, private val surFermeture: () -> Unit) {

    private val fenetre = Dialog(ctx)
    private val message = texte(16f, Couleur.TEXTE_2).apply { text = "Touche ce que tu mets dedans, le cycle démarre tout de suite." }
    private val fermerSeule = Runnable { fermer() }
    private var envoye = false

    private fun dp(v: Int): Int = Decor.dp(ctx, v.toFloat())

    private fun texte(taille: Float, couleur: Int, poids: Int = 400) = TextView(ctx).apply {
        setTextSize(TypedValue.COMPLEX_UNIT_SP, taille)
        setTextColor(couleur)
        typeface = Polices.texte(ctx, poids)
    }

    fun ouvrir() {
        val ecran = ctx.resources.configuration
        val colonnes = if (ecran.screenWidthDp >= 900) 4 else if (ecran.screenWidthDp >= 600) 3 else 2
        val grille = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        for ((n, groupe) in p.liste.chunked(colonnes).withIndex()) {
            val rangee = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
            for (i in 0 until colonnes) {
                val lp = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.MATCH_PARENT, 1f).apply { if (i > 0) marginStart = dp(10) }
                // Une case vide garde la largeur des autres sur la dernière rangée.
                rangee.addView(groupe.getOrNull(i)?.let { case(it) } ?: android.view.View(ctx), lp)
            }
            grille.addView(rangee, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(76)).apply { if (n > 0) topMargin = dp(10) })
        }
        val entete = LinearLayout(ctx).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(texte(24f, Couleur.TEXTE, 500).apply { text = p.machine }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(texte(16f, Couleur.TEXTE, 500).apply {
                text = "Fermer"
                gravity = Gravity.CENTER
                setPadding(dp(20), 0, dp(20), 0)
                background = Decor.fondBouton(ctx, Couleur.CHAMP, 14f)
                setOnClickListener { fermer() }
            }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(48)))
        }
        val pile = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(20), dp(24), dp(24))
            // Filet clair : sur l'accueil noir, un panneau noir n'aurait pas de bord.
            background = Decor.degrade(ctx, Decor.melange(Couleur.PANNEAU, Couleur.CHAMP, 0.45f), Decor.melange(Couleur.PANNEAU, Couleur.CHAMP, 0.25f), 24f, Couleur.CHAMP_BORD)
            addView(entete)
            addView(message, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                topMargin = dp(4); bottomMargin = dp(16)
            })
            addView(ScrollView(ctx).apply { addView(grille) })
        }
        fenetre.requestWindowFeature(Window.FEATURE_NO_TITLE)
        fenetre.setContentView(pile)
        fenetre.setCanceledOnTouchOutside(true)
        fenetre.setOnDismissListener {
            message.removeCallbacks(fermerSeule)
            surFermeture()
        }
        fenetre.window?.apply {
            setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
            setLayout((ctx.resources.displayMetrics.widthPixels * 0.92f).toInt(), LinearLayout.LayoutParams.WRAP_CONTENT)
        }
        // Sans le focus au moment de s'ouvrir, la fenêtre ne fait pas revenir les barres du système sur l'accueil plein écran.
        fenetre.window?.setFlags(WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE, WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE)
        fenetre.show()
        fenetre.window?.let {
            if (SatelliteService.station(ctx)) {
                if (Build.VERSION.SDK_INT >= 30) {
                    it.insetsController?.hide(WindowInsets.Type.systemBars())
                    it.insetsController?.systemBarsBehavior = android.view.WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                } else {
                    @Suppress("DEPRECATION")
                    it.decorView.systemUiVisibility = ctx.window.decorView.systemUiVisibility
                }
            }
            it.clearFlags(WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE)
        }
        message.postDelayed(fermerSeule, DUREE_MS)
    }

    fun fermer() {
        if (fenetre.isShowing) fenetre.dismiss()
    }

    private fun case(x: ProgrammesMachine.Programme) = LinearLayout(ctx).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(16), dp(8), dp(12), dp(8))
        background = Decor.fondBouton(ctx, Couleur.CHAMP, 16f)
        contentDescription = listOf(x.nom, x.detail).filter { it.isNotEmpty() }.joinToString(", ")
        addView(texte(18f, Couleur.TEXTE, 500).apply { text = x.nom; maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END })
        if (x.detail.isNotEmpty()) addView(texte(14f, Couleur.TEXTE_2).apply { text = x.detail; maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END })
        setOnClickListener { lancer(x) }
    }

    /** Un seul envoi par fenêtre : un double toucher ne lance pas deux programmes. */
    private fun lancer(x: ProgrammesMachine.Programme) {
        if (envoye) return
        val action = Etat.actionService
        val refus = Securite.verifier(p.verification(x), personne = Etat.courant.quiParle())
        if (action == null || refus != null) {
            message.setTextColor(Couleur.ORANGE)
            message.text = if (action == null) "${ConfigMaison.NOM_ASSISTANT} est à l'arrêt : commande non envoyée" else "Je ne le fais pas : $refus"
            return
        }
        envoye = true
        action(ProgrammesMachine.SERVICE, p.corps(x), p.verification(x))
        message.setTextColor(Couleur.TEXTE)
        message.text = "J'envoie « ${x.nom} » à la machine."
        message.removeCallbacks(fermerSeule)
        message.postDelayed(fermerSeule, 1800L)
    }

    private companion object {
        const val DUREE_MS = 120_000L
    }
}
