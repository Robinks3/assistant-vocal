package assistant.vocal.jarvis

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.util.Log

/**
 * Retour du réseau (0.55.0). Après une coupure de courant, le routeur redémarre et le Wi-Fi revient bien après la
 * tablette. Sans ce signal, la tablette attendait la fin de son délai de relance avant de retenter. Ici, chaque réseau
 * par défaut qui apparaît (Wi-Fi revenu, changement de réseau) appelle [revenu], qui relance les connexions tout de
 * suite. Le premier appel d'Android, à l'inscription, ne compte pas : rien n'a encore été perdu.
 */
class SurveillanceReseau(contexte: Context, private val revenu: () -> Unit) : AutoCloseable {

    private val cm = contexte.applicationContext.getSystemService(ConnectivityManager::class.java)
    @Volatile private var actuel: Network? = null
    @Volatile private var inscrit = false

    private val rappel = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            val avant = actuel
            actuel = network
            if (avant == network) return
            if (avant == null && !perdu) return // premier appel, à l'inscription
            perdu = false
            Log.i(TAG, "Réseau disponible ($network) : relance des connexions")
            try {
                revenu()
            } catch (e: Exception) {
                Log.w(TAG, "Relance au retour du réseau en erreur", e)
            }
        }

        override fun onLost(network: Network) {
            if (network != actuel) return
            actuel = null
            perdu = true
            Log.w(TAG, "Réseau perdu ($network)")
        }

        override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
            // Réseau « validé » de nouveau (routeur revenu sans perte du Wi-Fi) : même relance.
            val valide = caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
            if (valide && !valideAvant && network == actuel && inscrit) {
                valideAvant = true
                try {
                    revenu()
                } catch (e: Exception) {
                    Log.w(TAG, "Relance au retour du réseau en erreur", e)
                }
                return
            }
            valideAvant = valide
        }
    }

    @Volatile private var perdu = false
    @Volatile private var valideAvant = true

    fun demarrer() {
        if (inscrit || cm == null) return
        try {
            cm.registerDefaultNetworkCallback(rappel)
            inscrit = true
        } catch (e: Exception) {
            Log.w(TAG, "Surveillance du réseau impossible", e)
        }
    }

    override fun close() {
        if (!inscrit) return
        inscrit = false
        try {
            cm?.unregisterNetworkCallback(rappel)
        } catch (_: Exception) {
        }
    }

    private companion object {
        const val TAG = "JarvisReseau"
    }
}
