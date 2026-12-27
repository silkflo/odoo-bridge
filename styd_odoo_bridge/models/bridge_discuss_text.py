"""Discuss assistant: what the bot says, and how STYD's answers become a message.

Pure Python (no ORM, no I/O). Everything that comes from STYD or from a user
is DATA: it is escaped, never interpreted, and the only markup in a posted
message is the markup built here (paragraphs, line breaks, a table, an
emphasis, numbered steps, and a button-styled link to one of the module's
own screens). Text that looks like a secret is hidden before anything is posted.
Contract: docs/DISCUSS_CONTRACT.md.
"""

import math
import re
import urllib.parse

from markupsafe import Markup, escape

from . import bridge_channel_protocol as proto

QUESTION_MAX = 2000
ANSWER_TEXT_MAX = 8000
UNDERSTOOD_MAX = 500
MESSAGE_MAX = 1000
TITLE_MAX = 200
TABLES_MAX = 5
COLUMNS_MAX = 20
ROWS_MAX = 200
CELL_MAX = 500
CODE_RE = re.compile(r"^[a-z_]{1,64}$")
LANG_RE = re.compile(r"^[A-Za-z]{2,3}(_[A-Za-z0-9]{2,4})?(@[A-Za-z]+)?$")

ANSWER_STATUSES = ("answered", "refused", "error")

LANGS = ("en", "fr", "es", "de", "it", "nl", "pt")

# key -> {lang: text}. Kept short: the bot speaks in one line.
MESSAGES = {
    "welcome": {
        "en": "Hello, I'm Speak To Your Database. Ask me questions about your Odoo data here, or mention me in a channel. I answer with your own Odoo access rights.",
        "fr": "Bonjour, je suis Speak To Your Database. Posez-moi ici vos questions sur vos données Odoo, ou mentionnez-moi dans un canal. Je réponds avec vos propres droits d'accès Odoo.",
        "es": "Hola, soy Speak To Your Database. Hágame aquí preguntas sobre sus datos de Odoo, o mencióneme en un canal. Respondo con sus propios permisos de Odoo.",
        "de": "Hallo, ich bin Speak To Your Database. Stellen Sie mir hier Fragen zu Ihren Odoo-Daten oder erwähnen Sie mich in einem Kanal. Ich antworte mit Ihren eigenen Odoo-Zugriffsrechten.",
        "it": "Ciao, sono Speak To Your Database. Mi faccia qui domande sui suoi dati Odoo, o mi menzioni in un canale. Rispondo con i suoi permessi Odoo.",
        "nl": "Hallo, ik ben Speak To Your Database. Stel mij hier vragen over uw Odoo-gegevens, of noem mij in een kanaal. Ik antwoord met uw eigen Odoo-toegangsrechten.",
        "pt": "Olá, sou o Speak To Your Database. Faça-me aqui perguntas sobre os seus dados do Odoo, ou mencione-me num canal. Respondo com os seus próprios acessos do Odoo.",
    },
    "answered_in_dm": {
        "en": "I've answered you in a direct message.",
        "fr": "Je vous ai répondu en message direct.",
        "es": "Le he respondido en un mensaje directo.",
        "de": "Ich habe Ihnen in einer Direktnachricht geantwortet.",
        "it": "Le ho risposto in un messaggio diretto.",
        "nl": "Ik heb u geantwoord in een direct bericht.",
        "pt": "Respondi-lhe numa mensagem direta.",
    },
    "looking": {
        "en": "Looking it up…",
        "fr": "Je cherche…",
        "es": "Lo estoy buscando…",
        "de": "Ich schaue nach…",
        "it": "Sto cercando…",
        "nl": "Ik zoek het op…",
        "pt": "A procurar…",
    },
    # Refused with no setting of this Odoo to name (STYD itself refuses the person).
    "not_allowed": {
        "en": "You can't ask Speak To Your Database in Odoo. Please ask your Odoo administrator, or the owner of your Speak To Your Database workspace.",
        "fr": "Vous ne pouvez pas interroger Speak To Your Database dans Odoo. Adressez-vous à votre administrateur Odoo, ou au propriétaire de votre espace Speak To Your Database.",
        "es": "No puede preguntar a Speak To Your Database en Odoo. Consulte a su administrador de Odoo o al propietario de su espacio de Speak To Your Database.",
        "de": "Sie können Speak To Your Database in Odoo nicht fragen. Wenden Sie sich an Ihren Odoo-Administrator oder an den Inhaber Ihres Speak To Your Database-Arbeitsbereichs.",
        "it": "Non può fare domande a Speak To Your Database in Odoo. Chieda al suo amministratore Odoo o al proprietario del suo spazio Speak To Your Database.",
        "nl": "U kunt Speak To Your Database in Odoo niets vragen. Vraag het uw Odoo-beheerder, of de eigenaar van uw Speak To Your Database-werkruimte.",
        "pt": "Não pode perguntar ao Speak To Your Database no Odoo. Fale com o seu administrador do Odoo ou com o proprietário do seu espaço Speak To Your Database.",
    },
    # Refused by "Only members of the STYD group": what the administrator does.
    "not_allowed_group": {
        "en": "You can't ask Speak To Your Database in Odoo: you are not in the group that may use it. Ask your Odoo administrator to add you to the group \"Speak To Your Database: member\" (Settings > Users & Companies > Groups, in developer mode).",
        "fr": "Vous ne pouvez pas interroger Speak To Your Database dans Odoo : vous n'êtes pas dans le groupe qui peut l'utiliser. Demandez à votre administrateur Odoo de vous ajouter au groupe \"Speak To Your Database: member\" (Paramètres > Utilisateurs et sociétés > Groupes, en mode développeur).",
        "es": "No puede preguntar a Speak To Your Database en Odoo: no está en el grupo que puede usarlo. Pida a su administrador de Odoo que le añada al grupo \"Speak To Your Database: member\" (Ajustes > Usuarios y compañías > Grupos, en modo desarrollador).",
        "de": "Sie können Speak To Your Database in Odoo nicht fragen: Sie sind nicht in der Gruppe, die es nutzen darf. Bitten Sie Ihren Odoo-Administrator, Sie zur Gruppe \"Speak To Your Database: member\" hinzuzufügen (Einstellungen > Benutzer & Unternehmen > Gruppen, im Entwicklermodus).",
        "it": "Non può fare domande a Speak To Your Database in Odoo: non è nel gruppo che può usarlo. Chieda al suo amministratore Odoo di aggiungerla al gruppo \"Speak To Your Database: member\" (Impostazioni > Utenti e aziende > Gruppi, in modalità sviluppatore).",
        "nl": "U kunt Speak To Your Database in Odoo niets vragen: u zit niet in de groep die het mag gebruiken. Vraag uw Odoo-beheerder om u toe te voegen aan de groep \"Speak To Your Database: member\" (Instellingen > Gebruikers & Bedrijven > Groepen, in de ontwikkelaarsmodus).",
        "pt": "Não pode perguntar ao Speak To Your Database no Odoo: não está no grupo que o pode usar. Peça ao seu administrador do Odoo que o adicione ao grupo \"Speak To Your Database: member\" (Definições > Utilizadores e Empresas > Grupos, em modo de programador).",
    },
    # Refused by the "Who may ask" setting: its name (in English, as the screen shows it).
    "not_allowed_audience": {
        "en": "You can't ask Speak To Your Database in Odoo: you are not among the people who may ask. Ask your Odoo administrator to change Who may ask in Settings > Speak To Your Database > Discuss assistant.",
        "fr": "Vous ne pouvez pas interroger Speak To Your Database dans Odoo : vous ne faites pas partie des personnes qui peuvent poser des questions. Demandez à votre administrateur Odoo de modifier Who may ask dans Paramètres > Speak To Your Database > Discuss assistant.",
        "es": "No puede preguntar a Speak To Your Database en Odoo: no está entre las personas que pueden preguntar. Pida a su administrador de Odoo que cambie Who may ask en Ajustes > Speak To Your Database > Discuss assistant.",
        "de": "Sie können Speak To Your Database in Odoo nicht fragen: Sie gehören nicht zu den Personen, die fragen dürfen. Bitten Sie Ihren Odoo-Administrator, Who may ask unter Einstellungen > Speak To Your Database > Discuss assistant zu ändern.",
        "it": "Non può fare domande a Speak To Your Database in Odoo: non è tra le persone che possono fare domande. Chieda al suo amministratore Odoo di modificare Who may ask in Impostazioni > Speak To Your Database > Discuss assistant.",
        "nl": "U kunt Speak To Your Database in Odoo niets vragen: u hoort niet bij de personen die vragen mogen stellen. Vraag uw Odoo-beheerder om Who may ask te wijzigen in Instellingen > Speak To Your Database > Discuss assistant.",
        "pt": "Não pode perguntar ao Speak To Your Database no Odoo: não está entre as pessoas que podem perguntar. Peça ao seu administrador do Odoo que altere Who may ask em Definições > Speak To Your Database > Discuss assistant.",
    },
    "disabled": {
        "en": "The Speak To Your Database assistant is switched off in this Odoo. Please ask your Odoo administrator.",
        "fr": "L'assistant Speak To Your Database est désactivé dans cet Odoo. Demandez à votre administrateur Odoo.",
        "es": "El asistente de Speak To Your Database está desactivado en este Odoo. Consulte a su administrador de Odoo.",
        "de": "Der Speak To Your Database-Assistent ist in diesem Odoo ausgeschaltet. Fragen Sie Ihren Odoo-Administrator.",
        "it": "L'assistente Speak To Your Database è disattivato in questo Odoo. Chieda al suo amministratore Odoo.",
        "nl": "De Speak To Your Database-assistent staat uit in deze Odoo. Vraag het uw Odoo-beheerder.",
        "pt": "O assistente Speak To Your Database está desligado neste Odoo. Fale com o seu administrador do Odoo.",
    },
    "not_connected": {
        "en": "This Odoo is not connected to Speak To Your Database right now. Please ask your Odoo administrator.",
        "fr": "Cet Odoo n'est pas connecté à Speak To Your Database pour le moment. Demandez à votre administrateur Odoo.",
        "es": "Este Odoo no está conectado a Speak To Your Database en este momento. Consulte a su administrador de Odoo.",
        "de": "Dieses Odoo ist gerade nicht mit Speak To Your Database verbunden. Fragen Sie Ihren Odoo-Administrator.",
        "it": "Questo Odoo non è collegato a Speak To Your Database in questo momento. Chieda al suo amministratore Odoo.",
        "nl": "Deze Odoo is nu niet verbonden met Speak To Your Database. Vraag het uw Odoo-beheerder.",
        "pt": "Este Odoo não está ligado ao Speak To Your Database neste momento. Fale com o seu administrador do Odoo.",
    },
    # Not connected, said by what is actually missing (Discuss needs the outbound
    # connection; the token path serves AI apps only), as a short headline, the
    # link to the screen as a button on its own line, then numbered steps (see
    # guide_line). Menu and button names stay in English: they are the screen
    # names of this module and of the Speak To Your Database app.
    "setup_needed": {
        "en": "Discuss isn't set up yet (it takes 2 minutes):",
        "fr": "Discuss n'est pas encore configuré (cela prend 2 minutes) :",
        "es": "Discuss aún no está configurado (se tarda 2 minutos):",
        "de": "Discuss ist noch nicht eingerichtet (dauert 2 Minuten):",
        "it": "Discuss non è ancora configurato (ci vogliono 2 minuti):",
        "nl": "Discuss is nog niet ingesteld (duurt 2 minuten):",
        "pt": "O Discuss ainda não está configurado (demora 2 minutos):",
    },
    # The pairing screen (the button above) turns the Bridge on in one click.
    "setup_step_bridge": {
        "en": "The Bridge is off: on the pairing screen, click Turn on the Bridge.",
        "fr": "Le Bridge est désactivé : sur l'écran d'appairage, cliquez sur Turn on the Bridge.",
        "es": "El Bridge está desactivado: en la pantalla de vinculación, haga clic en Turn on the Bridge.",
        "de": "Die Bridge ist ausgeschaltet: Klicken Sie auf dem Kopplungsbildschirm auf Turn on the Bridge.",
        "it": "Il Bridge è disattivato: nella schermata di abbinamento, clicchi su Turn on the Bridge.",
        "nl": "De Bridge staat uit: klik op het koppelscherm op Turn on the Bridge.",
        "pt": "O Bridge está desligado: no ecrã de ligação, clique em Turn on the Bridge.",
    },
    "setup_step_code": {
        "en": "Click Show pairing code.",
        "fr": "Cliquez sur Show pairing code.",
        "es": "Haga clic en Show pairing code.",
        "de": "Klicken Sie auf Show pairing code.",
        "it": "Clicchi su Show pairing code.",
        "nl": "Klik op Show pairing code.",
        "pt": "Clique em Show pairing code.",
    },
    "setup_step_styd": {
        "en": "In Speak To Your Database: Settings > Connections > Switch to the outbound connection (or Connect with a code), and type the code.",
        "fr": "Dans Speak To Your Database : Settings > Connections > Switch to the outbound connection (ou Connect with a code), puis saisissez le code.",
        "es": "En Speak To Your Database: Settings > Connections > Switch to the outbound connection (o Connect with a code), e introduzca el código.",
        "de": "In Speak To Your Database: Settings > Connections > Switch to the outbound connection (oder Connect with a code), und geben Sie den Code ein.",
        "it": "In Speak To Your Database: Settings > Connections > Switch to the outbound connection (o Connect with a code), e digiti il codice.",
        "nl": "In Speak To Your Database: Settings > Connections > Switch to the outbound connection (of Connect with a code), en typ de code.",
        "pt": "No Speak To Your Database: Settings > Connections > Switch to the outbound connection (ou Connect with a code), e escreva o código.",
    },
    "setup_step_approve": {
        "en": "Approved: automatically if it's you (same email), otherwise click Approve.",
        "fr": "Approuvé : automatiquement si c'est vous (même e-mail), sinon cliquez sur Approve.",
        "es": "Aprobado: automáticamente si es usted (mismo correo), si no, haga clic en Approve.",
        "de": "Genehmigt: automatisch, wenn Sie es sind (gleiche E-Mail), sonst klicken Sie auf Approve.",
        "it": "Approvato: automaticamente se è lei (stessa email), altrimenti clicchi su Approve.",
        "nl": "Goedgekeurd: automatisch als u het bent (zelfde e-mail), anders klikt u op Approve.",
        "pt": "Aprovado: automaticamente se for você (mesmo e-mail), senão clique em Approve.",
    },
    "token_connected": {
        "en": "AI apps already work (this Odoo is connected by token).",
        "fr": "Les applications d'IA fonctionnent déjà (cet Odoo est connecté par jeton).",
        "es": "Las aplicaciones de IA ya funcionan (este Odoo está conectado por token).",
        "de": "KI-Apps funktionieren bereits (dieses Odoo ist per Token verbunden).",
        "it": "Le app di IA funzionano già (questo Odoo è collegato tramite token).",
        "nl": "AI-apps werken al (deze Odoo is via een token verbonden).",
        "pt": "As aplicações de IA já funcionam (este Odoo está ligado por token).",
    },
    "setup_repeat": {
        "en": "Not connected yet: follow the steps above, or open the pairing screen.",
        "fr": "Pas encore connecté : suivez les étapes ci-dessus, ou ouvrez l'écran d'appairage.",
        "es": "Aún sin conexión: siga los pasos de arriba o abra la pantalla de vinculación.",
        "de": "Noch nicht verbunden: Folgen Sie den Schritten oben oder öffnen Sie den Kopplungsbildschirm.",
        "it": "Non ancora collegato: segua i passaggi qui sopra o apra la schermata di abbinamento.",
        "nl": "Nog niet verbonden: volg de stappen hierboven of open het koppelscherm.",
        "pt": "Ainda não ligado: siga os passos acima ou abra o ecrã de ligação.",
    },
    "approve_pairing": {
        "en": "Discuss is almost set up. A pairing is waiting for your approval:",
        "fr": "Discuss est presque configuré. Un appairage attend votre approbation :",
        "es": "Discuss está casi configurado. Una vinculación espera su aprobación:",
        "de": "Discuss ist fast eingerichtet. Eine Kopplung wartet auf Ihre Genehmigung:",
        "it": "Discuss è quasi configurato. Un abbinamento attende la sua approvazione:",
        "nl": "Discuss is bijna ingesteld. Een koppeling wacht op uw goedkeuring:",
        "pt": "O Discuss está quase configurado. Uma ligação aguarda a sua aprovação:",
    },
    "approve_step": {
        "en": "Check the workspace name and click Approve (or Refuse if you did not start it).",
        "fr": "Vérifiez le nom de l'espace et cliquez sur Approve (ou Refuse si vous ne l'avez pas lancé).",
        "es": "Compruebe el nombre del espacio y haga clic en Approve (o Refuse si no la inició).",
        "de": "Prüfen Sie den Namen des Arbeitsbereichs und klicken Sie auf Approve (oder Refuse, wenn Sie sie nicht gestartet haben).",
        "it": "Verifichi il nome dello spazio e clicchi su Approve (o Refuse se non l'ha avviato lei).",
        "nl": "Controleer de naam van de werkruimte en klik op Approve (of Refuse als u ze niet hebt gestart).",
        "pt": "Verifique o nome do espaço e clique em Approve (ou Refuse se não a iniciou).",
    },
    "ask_admin_setup": {
        "en": "Discuss isn't set up yet. Ask your Odoo administrator to connect it in Speak To Your Database > Connection Setup.",
        "fr": "Discuss n'est pas encore configuré. Demandez à votre administrateur Odoo de le connecter dans Speak To Your Database > Connection Setup.",
        "es": "Discuss aún no está configurado. Pida a su administrador de Odoo que lo conecte en Speak To Your Database > Connection Setup.",
        "de": "Discuss ist noch nicht eingerichtet. Bitten Sie Ihren Odoo-Administrator, es unter Speak To Your Database > Connection Setup zu verbinden.",
        "it": "Discuss non è ancora configurato. Chieda al suo amministratore Odoo di collegarlo in Speak To Your Database > Connection Setup.",
        "nl": "Discuss is nog niet ingesteld. Vraag uw Odoo-beheerder het te verbinden in Speak To Your Database > Connection Setup.",
        "pt": "O Discuss ainda não está configurado. Peça ao seu administrador do Odoo para o ligar em Speak To Your Database > Connection Setup.",
    },
    "bridge_off": {
        "en": "The Speak To Your Database Bridge is switched off, so Discuss cannot ask. Switch on Bridge Enabled in Speak To Your Database > Connection Setup.",
        "fr": "Le Bridge Speak To Your Database est désactivé, Discuss ne peut donc pas poser de questions. Activez Bridge Enabled dans Speak To Your Database > Connection Setup.",
        "es": "El Bridge de Speak To Your Database está desactivado, así que Discuss no puede preguntar. Active Bridge Enabled en Speak To Your Database > Connection Setup.",
        "de": "Die Speak To Your Database Bridge ist ausgeschaltet, daher kann Discuss nicht fragen. Schalten Sie Bridge Enabled unter Speak To Your Database > Connection Setup ein.",
        "it": "Il Bridge di Speak To Your Database è disattivato, quindi Discuss non può fare domande. Attivi Bridge Enabled in Speak To Your Database > Connection Setup.",
        "nl": "De Speak To Your Database Bridge staat uit, dus Discuss kan niets vragen. Zet Bridge Enabled aan in Speak To Your Database > Connection Setup.",
        "pt": "O Bridge do Speak To Your Database está desligado, por isso o Discuss não pode perguntar. Ative Bridge Enabled em Speak To Your Database > Connection Setup.",
    },
    "choose_workspace": {
        "en": "This Odoo is paired with several Speak To Your Database workspaces. Choose the one answering in Discuss in Settings > Speak To Your Database > Discuss assistant > Workspace answering in Discuss.",
        "fr": "Cet Odoo est appairé à plusieurs espaces Speak To Your Database. Choisissez celui qui répond dans Discuss dans Paramètres > Speak To Your Database > Discuss assistant > Workspace answering in Discuss.",
        "es": "Este Odoo está vinculado a varios espacios de Speak To Your Database. Elija el que responde en Discuss en Ajustes > Speak To Your Database > Discuss assistant > Workspace answering in Discuss.",
        "de": "Dieses Odoo ist mit mehreren Speak To Your Database-Arbeitsbereichen gekoppelt. Wählen Sie den, der in Discuss antwortet, unter Einstellungen > Speak To Your Database > Discuss assistant > Workspace answering in Discuss.",
        "it": "Questo Odoo è abbinato a più spazi Speak To Your Database. Scelga quello che risponde in Discuss in Impostazioni > Speak To Your Database > Discuss assistant > Workspace answering in Discuss.",
        "nl": "Deze Odoo is gekoppeld aan meerdere Speak To Your Database-werkruimtes. Kies de werkruimte die in Discuss antwoordt in Instellingen > Speak To Your Database > Discuss assistant > Workspace answering in Discuss.",
        "pt": "Este Odoo está ligado a vários espaços do Speak To Your Database. Escolha o que responde no Discuss em Definições > Speak To Your Database > Discuss assistant > Workspace answering in Discuss.",
    },
    # The same lines as "disabled" and "not_allowed_...", for an Odoo administrator:
    # the setting to change, with the Settings button (anyone else asks them).
    "disabled_admin": {
        "en": "The Speak To Your Database assistant is switched off in this Odoo. Switch on Discuss assistant in Settings > Speak To Your Database.",
        "fr": "L'assistant Speak To Your Database est désactivé dans cet Odoo. Activez Discuss assistant dans Paramètres > Speak To Your Database.",
        "es": "El asistente de Speak To Your Database está desactivado en este Odoo. Active Discuss assistant en Ajustes > Speak To Your Database.",
        "de": "Der Speak To Your Database-Assistent ist in diesem Odoo ausgeschaltet. Schalten Sie Discuss assistant unter Einstellungen > Speak To Your Database ein.",
        "it": "L'assistente Speak To Your Database è disattivato in questo Odoo. Attivi Discuss assistant in Impostazioni > Speak To Your Database.",
        "nl": "De Speak To Your Database-assistent staat uit in deze Odoo. Zet Discuss assistant aan in Instellingen > Speak To Your Database.",
        "pt": "O assistente Speak To Your Database está desligado neste Odoo. Ative Discuss assistant em Definições > Speak To Your Database.",
    },
    "not_allowed_group_admin": {
        "en": "You can't ask Speak To Your Database in Odoo: you are not in the group that may use it. Add yourself to the group \"Speak To Your Database: member\" (Settings > Users & Companies > Groups, in developer mode), or turn off Only members of the STYD group in Settings > Speak To Your Database.",
        "fr": "Vous ne pouvez pas interroger Speak To Your Database dans Odoo : vous n'êtes pas dans le groupe qui peut l'utiliser. Ajoutez-vous au groupe \"Speak To Your Database: member\" (Paramètres > Utilisateurs et sociétés > Groupes, en mode développeur), ou désactivez Only members of the STYD group dans Paramètres > Speak To Your Database.",
        "es": "No puede preguntar a Speak To Your Database en Odoo: no está en el grupo que puede usarlo. Añádase al grupo \"Speak To Your Database: member\" (Ajustes > Usuarios y compañías > Grupos, en modo desarrollador) o desactive Only members of the STYD group en Ajustes > Speak To Your Database.",
        "de": "Sie können Speak To Your Database in Odoo nicht fragen: Sie sind nicht in der Gruppe, die es nutzen darf. Fügen Sie sich zur Gruppe \"Speak To Your Database: member\" hinzu (Einstellungen > Benutzer & Unternehmen > Gruppen, im Entwicklermodus), oder schalten Sie Only members of the STYD group unter Einstellungen > Speak To Your Database aus.",
        "it": "Non può fare domande a Speak To Your Database in Odoo: non è nel gruppo che può usarlo. Si aggiunga al gruppo \"Speak To Your Database: member\" (Impostazioni > Utenti e aziende > Gruppi, in modalità sviluppatore), oppure disattivi Only members of the STYD group in Impostazioni > Speak To Your Database.",
        "nl": "U kunt Speak To Your Database in Odoo niets vragen: u zit niet in de groep die het mag gebruiken. Voeg uzelf toe aan de groep \"Speak To Your Database: member\" (Instellingen > Gebruikers & Bedrijven > Groepen, in de ontwikkelaarsmodus), of zet Only members of the STYD group uit in Instellingen > Speak To Your Database.",
        "pt": "Não pode perguntar ao Speak To Your Database no Odoo: não está no grupo que o pode usar. Adicione-se ao grupo \"Speak To Your Database: member\" (Definições > Utilizadores e Empresas > Grupos, em modo de programador), ou desative Only members of the STYD group em Definições > Speak To Your Database.",
    },
    "not_allowed_admin": {
        "en": "You are not among the users who may ask Speak To Your Database in Odoo. Change Who may ask in Settings > Speak To Your Database > Discuss assistant.",
        "fr": "Vous ne faites pas partie des utilisateurs qui peuvent interroger Speak To Your Database dans Odoo. Modifiez Who may ask dans Paramètres > Speak To Your Database > Discuss assistant.",
        "es": "No está entre los usuarios que pueden preguntar a Speak To Your Database en Odoo. Cambie Who may ask en Ajustes > Speak To Your Database > Discuss assistant.",
        "de": "Sie gehören nicht zu den Benutzern, die Speak To Your Database in Odoo fragen dürfen. Ändern Sie Who may ask unter Einstellungen > Speak To Your Database > Discuss assistant.",
        "it": "Non è tra gli utenti che possono fare domande a Speak To Your Database in Odoo. Modifichi Who may ask in Impostazioni > Speak To Your Database > Discuss assistant.",
        "nl": "U hoort niet bij de gebruikers die Speak To Your Database in Odoo iets mogen vragen. Wijzig Who may ask in Instellingen > Speak To Your Database > Discuss assistant.",
        "pt": "Não está entre os utilizadores que podem perguntar ao Speak To Your Database no Odoo. Altere Who may ask em Definições > Speak To Your Database > Discuss assistant.",
    },
    "open_settings": {
        "en": "Open Settings > Speak To Your Database",
        "fr": "Ouvrir Paramètres > Speak To Your Database",
        "es": "Abrir Ajustes > Speak To Your Database",
        "de": "Einstellungen > Speak To Your Database öffnen",
        "it": "Apri Impostazioni > Speak To Your Database",
        "nl": "Instellingen > Speak To Your Database openen",
        "pt": "Abrir Definições > Speak To Your Database",
    },
    "open_pairing_screen": {
        "en": "Open the pairing screen",
        "fr": "Ouvrir l'écran d'appairage",
        "es": "Abrir la pantalla de vinculación",
        "de": "Kopplungsbildschirm öffnen",
        "it": "Apri la schermata di abbinamento",
        "nl": "Koppelscherm openen",
        "pt": "Abrir o ecrã de ligação",
    },
    "open_setup_screen": {
        "en": "Open Connection Setup", "fr": "Ouvrir Connection Setup", "es": "Abrir Connection Setup",
        "de": "Connection Setup öffnen", "it": "Apri Connection Setup", "nl": "Connection Setup openen",
        "pt": "Abrir Connection Setup",
    },
    "rate_user": {
        "en": "You have asked many questions in a short time. Please try again in a few minutes.",
        "fr": "Vous avez posé beaucoup de questions en peu de temps. Réessayez dans quelques minutes.",
        "es": "Ha hecho muchas preguntas en poco tiempo. Vuelva a intentarlo en unos minutos.",
        "de": "Sie haben in kurzer Zeit viele Fragen gestellt. Bitte versuchen Sie es in ein paar Minuten erneut.",
        "it": "Ha fatto molte domande in poco tempo. Riprovi tra qualche minuto.",
        "nl": "U hebt veel vragen gesteld in korte tijd. Probeer het over een paar minuten opnieuw.",
        "pt": "Fez muitas perguntas em pouco tempo. Tente novamente dentro de alguns minutos.",
    },
    "rate_db": {
        "en": "This Odoo has reached its limit of questions for now. Please try again later.",
        "fr": "Cet Odoo a atteint sa limite de questions pour le moment. Réessayez plus tard.",
        "es": "Este Odoo ha alcanzado su límite de preguntas por ahora. Vuelva a intentarlo más tarde.",
        "de": "Dieses Odoo hat sein Fragenlimit vorerst erreicht. Bitte versuchen Sie es später erneut.",
        "it": "Questo Odoo ha raggiunto per ora il limite di domande. Riprovi più tardi.",
        "nl": "Deze Odoo heeft voorlopig het maximum aantal vragen bereikt. Probeer het later opnieuw.",
        "pt": "Este Odoo atingiu o limite de perguntas por agora. Tente novamente mais tarde.",
    },
    "empty": {
        "en": "Ask me a question about your data, for example: \"What were our sales last month?\"",
        "fr": "Posez-moi une question sur vos données, par exemple : « Quelles ont été nos ventes le mois dernier ? »",
        "es": "Hágame una pregunta sobre sus datos, por ejemplo: «¿Cuánto vendimos el mes pasado?»",
        "de": "Stellen Sie mir eine Frage zu Ihren Daten, zum Beispiel: „Wie hoch war unser Umsatz letzten Monat?“",
        "it": "Mi faccia una domanda sui suoi dati, per esempio: «Quanto abbiamo venduto il mese scorso?»",
        "nl": "Stel mij een vraag over uw gegevens, bijvoorbeeld: \"Wat was onze omzet vorige maand?\"",
        "pt": "Faça-me uma pergunta sobre os seus dados, por exemplo: «Quanto vendemos no mês passado?»",
    },
    "unreachable": {
        "en": "I could not reach Speak To Your Database. Please try again in a moment.",
        "fr": "Je n'ai pas pu joindre Speak To Your Database. Réessayez dans un instant.",
        "es": "No he podido contactar con Speak To Your Database. Vuelva a intentarlo en un momento.",
        "de": "Ich konnte Speak To Your Database nicht erreichen. Bitte versuchen Sie es gleich noch einmal.",
        "it": "Non sono riuscito a raggiungere Speak To Your Database. Riprovi tra un momento.",
        "nl": "Ik kon Speak To Your Database niet bereiken. Probeer het zo meteen opnieuw.",
        "pt": "Não consegui contactar o Speak To Your Database. Tente novamente daqui a pouco.",
    },
    "timeout": {
        "en": "Speak To Your Database did not answer in time. Please try again.",
        "fr": "Speak To Your Database n'a pas répondu à temps. Réessayez.",
        "es": "Speak To Your Database no respondió a tiempo. Vuelva a intentarlo.",
        "de": "Speak To Your Database hat nicht rechtzeitig geantwortet. Bitte versuchen Sie es erneut.",
        "it": "Speak To Your Database non ha risposto in tempo. Riprovi.",
        "nl": "Speak To Your Database heeft niet op tijd geantwoord. Probeer het opnieuw.",
        "pt": "O Speak To Your Database não respondeu a tempo. Tente novamente.",
    },
    "error": {
        "en": "Something went wrong while answering. Please try again.",
        "fr": "Un problème est survenu pendant la réponse. Réessayez.",
        "es": "Algo salió mal al responder. Vuelva a intentarlo.",
        "de": "Beim Antworten ist ein Fehler aufgetreten. Bitte versuchen Sie es erneut.",
        "it": "Qualcosa è andato storto durante la risposta. Riprovi.",
        "nl": "Er ging iets mis bij het antwoorden. Probeer het opnieuw.",
        "pt": "Algo correu mal ao responder. Tente novamente.",
    },
    "refused": {
        "en": "Speak To Your Database cannot answer this question.",
        "fr": "Speak To Your Database ne peut pas répondre à cette question.",
        "es": "Speak To Your Database no puede responder a esta pregunta.",
        "de": "Speak To Your Database kann diese Frage nicht beantworten.",
        "it": "Speak To Your Database non può rispondere a questa domanda.",
        "nl": "Speak To Your Database kan deze vraag niet beantwoorden.",
        "pt": "O Speak To Your Database não pode responder a esta pergunta.",
    },
    "discuss_off": {
        "en": "The Discuss assistant is not switched on for this workspace in Speak To Your Database. Please ask your administrator.",
        "fr": "L'assistant Discuss n'est pas activé pour cet espace dans Speak To Your Database. Demandez à votre administrateur.",
        "es": "El asistente de Discuss no está activado para este espacio en Speak To Your Database. Consulte a su administrador.",
        "de": "Der Discuss-Assistent ist für diesen Arbeitsbereich in Speak To Your Database nicht eingeschaltet. Fragen Sie Ihren Administrator.",
        "it": "L'assistente Discuss non è attivo per questo spazio in Speak To Your Database. Chieda al suo amministratore.",
        "nl": "De Discuss-assistent staat niet aan voor deze werkruimte in Speak To Your Database. Vraag het uw beheerder.",
        "pt": "O assistente do Discuss não está ativo para este espaço no Speak To Your Database. Fale com o seu administrador.",
    },
    "member_unknown": {
        "en": "Your Odoo user is not linked to a Speak To Your Database member. Please ask your administrator.",
        "fr": "Votre utilisateur Odoo n'est lié à aucun membre de Speak To Your Database. Demandez à votre administrateur.",
        "es": "Su usuario de Odoo no está vinculado a ningún miembro de Speak To Your Database. Consulte a su administrador.",
        "de": "Ihr Odoo-Benutzer ist mit keinem Mitglied von Speak To Your Database verknüpft. Fragen Sie Ihren Administrator.",
        "it": "Il suo utente Odoo non è collegato a un membro di Speak To Your Database. Chieda al suo amministratore.",
        "nl": "Uw Odoo-gebruiker is niet gekoppeld aan een lid van Speak To Your Database. Vraag het uw beheerder.",
        "pt": "O seu utilizador do Odoo não está ligado a um membro do Speak To Your Database. Fale com o seu administrador.",
    },
    "prompts_exhausted": {
        "en": "The Speak To Your Database plan has no questions left for now. Please ask your administrator.",
        "fr": "Le forfait Speak To Your Database n'a plus de questions disponibles pour le moment. Demandez à votre administrateur.",
        "es": "El plan de Speak To Your Database no tiene más preguntas disponibles por ahora. Consulte a su administrador.",
        "de": "Im Speak To Your Database-Tarif sind vorerst keine Fragen mehr übrig. Fragen Sie Ihren Administrator.",
        "it": "Il piano Speak To Your Database non ha più domande disponibili per ora. Chieda al suo amministratore.",
        "nl": "Het Speak To Your Database-abonnement heeft voorlopig geen vragen meer over. Vraag het uw beheerder.",
        "pt": "O plano do Speak To Your Database não tem mais perguntas disponíveis por agora. Fale com o seu administrador.",
    },
    "understood_as": {
        "en": "Understood as", "fr": "Compris comme", "es": "Entendido como", "de": "Verstanden als",
        "it": "Inteso come", "nl": "Begrepen als", "pt": "Entendido como",
    },
    "rows_shown": {
        "en": "Showing {shown} of {total} rows.",
        "fr": "{shown} lignes affichées sur {total}.",
        "es": "Se muestran {shown} de {total} filas.",
        "de": "{shown} von {total} Zeilen angezeigt.",
        "it": "Mostrate {shown} righe su {total}.",
        "nl": "{shown} van {total} rijen getoond.",
        "pt": "A mostrar {shown} de {total} linhas.",
    },
    "pairing_waiting": {
        "en": "A Speak To Your Database workspace asks to connect to this Odoo: {name}.",
        "fr": "Un espace Speak To Your Database demande à se connecter à cet Odoo : {name}.",
        "es": "Un espacio de Speak To Your Database pide conectarse a este Odoo: {name}.",
        "de": "Ein Speak To Your Database-Arbeitsbereich möchte sich mit diesem Odoo verbinden: {name}.",
        "it": "Uno spazio Speak To Your Database chiede di collegarsi a questo Odoo: {name}.",
        "nl": "Een Speak To Your Database-werkruimte vraagt verbinding met deze Odoo: {name}.",
        "pt": "Um espaço do Speak To Your Database pede para se ligar a este Odoo: {name}.",
    },
    "pairing_check": {
        "en": "Check it: workspace id {ref}, code typed by someone at {domain}.",
        "fr": "Vérifiez-le : id d'espace {ref}, code saisi par une personne de {domain}.",
        "es": "Compruébelo: id de espacio {ref}, código escrito por alguien de {domain}.",
        "de": "Prüfen Sie ihn: Arbeitsbereich-ID {ref}, Code eingegeben von jemandem bei {domain}.",
        "it": "Lo verifichi: id spazio {ref}, codice digitato da qualcuno di {domain}.",
        "nl": "Controleer: werkruimte-id {ref}, code getypt door iemand van {domain}.",
        "pt": "Verifique: id do espaço {ref}, código escrito por alguém de {domain}.",
    },
    "pairing_decide": {
        "en": "Click Approve, or Refuse if you did not start this pairing. Nothing is read before you approve.",
        "fr": "Cliquez sur Approve, ou sur Refuse si vous n'avez pas lancé cet appairage. Rien n'est lu avant votre approbation.",
        "es": "Haga clic en Approve, o en Refuse si no inició esta vinculación. No se lee nada antes de su aprobación.",
        "de": "Klicken Sie auf Approve, oder auf Refuse, wenn Sie diese Kopplung nicht gestartet haben. Vor Ihrer Genehmigung wird nichts gelesen.",
        "it": "Clicchi su Approve, o su Refuse se non ha avviato questo abbinamento. Nulla viene letto prima della sua approvazione.",
        "nl": "Klik op Approve, of op Refuse als u deze koppeling niet hebt gestart. Er wordt niets gelezen vóór uw goedkeuring.",
        "pt": "Clique em Approve, ou em Refuse se não iniciou esta ligação. Nada é lido antes da sua aprovação.",
    },
    # The pairing screen (Connect without opening a port), in the user's language.
    # Button names stay in English: they are the screen's own buttons.
    # The screen's title: breadcrumb, browser tab and heading.
    "page_title": {
        "en": "Connect without opening a port",
        "fr": "Se connecter sans ouvrir de port",
        "es": "Conectar sin abrir un puerto",
        "de": "Verbinden, ohne einen Port zu öffnen",
        "it": "Connettersi senza aprire una porta",
        "nl": "Verbinden zonder een poort te openen",
        "pt": "Ligar sem abrir uma porta",
    },
    "page_intro": {
        "en": "Odoo connects out to Speak To Your Database. No port to open, no firewall change. Read-only.",
        "fr": "Odoo se connecte vers Speak To Your Database. Aucun port à ouvrir, aucun pare-feu à modifier. Lecture seule.",
        "es": "Odoo se conecta hacia Speak To Your Database. Sin abrir puertos ni cambiar el cortafuegos. Solo lectura.",
        "de": "Odoo verbindet sich nach außen mit Speak To Your Database. Kein Port, keine Firewall-Änderung. Nur Lesezugriff.",
        "it": "Odoo si collega verso Speak To Your Database. Nessuna porta da aprire, nessun firewall da cambiare. Sola lettura.",
        "nl": "Odoo maakt zelf verbinding met Speak To Your Database. Geen poort openen, geen firewall wijzigen. Alleen lezen.",
        "pt": "O Odoo liga-se ao Speak To Your Database. Sem abrir portas nem mudar a firewall. Só leitura.",
    },
    "page_step_code": {
        "en": "Show the code.",
        "fr": "Affichez le code.",
        "es": "Muestre el código.",
        "de": "Zeigen Sie den Code an.",
        "it": "Mostri il codice.",
        "nl": "Toon de code.",
        "pt": "Mostre o código.",
    },
    "page_step_styd": {
        "en": "Type it in Speak To Your Database: Settings > Connections > Add a connection > Connect Odoo > Connect with a code.",
        "fr": "Saisissez-le dans Speak To Your Database : Settings > Connections > Add a connection > Connect Odoo > Connect with a code.",
        "es": "Escríbalo en Speak To Your Database: Settings > Connections > Add a connection > Connect Odoo > Connect with a code.",
        "de": "Geben Sie ihn in Speak To Your Database ein: Settings > Connections > Add a connection > Connect Odoo > Connect with a code.",
        "it": "Lo digiti in Speak To Your Database: Settings > Connections > Add a connection > Connect Odoo > Connect with a code.",
        "nl": "Typ hem in Speak To Your Database: Settings > Connections > Add a connection > Connect Odoo > Connect with a code.",
        "pt": "Escreva-o no Speak To Your Database: Settings > Connections > Add a connection > Connect Odoo > Connect with a code.",
    },
    "page_step_approve": {
        "en": "Approved: automatically if it's you (same email), or in one click.",
        "fr": "Approuvé : automatiquement si c'est vous (même e-mail), ou en un clic.",
        "es": "Aprobado: automáticamente si es usted (mismo correo), o con un clic.",
        "de": "Genehmigt: automatisch, wenn Sie es sind (gleiche E-Mail), oder mit einem Klick.",
        "it": "Approvato: automaticamente se è lei (stessa email), o con un clic.",
        "nl": "Goedgekeurd: automatisch als u het bent (zelfde e-mail), of met één klik.",
        "pt": "Aprovado: automaticamente se for você (mesmo e-mail), ou com um clique.",
    },
    "page_step_bridge": {
        "en": "Turn on the Bridge (it is off).",
        "fr": "Activez le Bridge (il est désactivé).",
        "es": "Active el Bridge (está desactivado).",
        "de": "Schalten Sie die Bridge ein (sie ist aus).",
        "it": "Attivi il Bridge (è disattivato).",
        "nl": "Zet de Bridge aan (hij staat uit).",
        "pt": "Ligue o Bridge (está desligado).",
    },
    "page_code_title": {
        "en": "Type this code in Speak To Your Database within 15 minutes:",
        "fr": "Saisissez ce code dans Speak To Your Database dans les 15 minutes :",
        "es": "Escriba este código en Speak To Your Database en menos de 15 minutos:",
        "de": "Geben Sie diesen Code innerhalb von 15 Minuten in Speak To Your Database ein:",
        "it": "Digiti questo codice in Speak To Your Database entro 15 minuti:",
        "nl": "Typ deze code binnen 15 minuten in Speak To Your Database:",
        "pt": "Escreva este código no Speak To Your Database dentro de 15 minutos:",
    },
    "page_code_wait": {
        "en": "This page updates by itself once the code is typed.",
        "fr": "Cette page se met à jour toute seule une fois le code saisi.",
        "es": "Esta página se actualiza sola en cuanto se escribe el código.",
        "de": "Diese Seite aktualisiert sich von selbst, sobald der Code eingegeben ist.",
        "it": "Questa pagina si aggiorna da sola quando il codice è stato digitato.",
        "nl": "Deze pagina werkt zichzelf bij zodra de code is getypt.",
        "pt": "Esta página atualiza-se sozinha quando o código for escrito.",
    },
    "page_code_never_share": {
        "en": "Never share this code, not even in a screenshot: whoever types it first connects. It works once.",
        "fr": "Ne partagez jamais ce code, même en capture d'écran : la première personne qui le saisit se connecte. Il ne sert qu'une fois.",
        "es": "No comparta nunca este código, ni en una captura: quien lo escriba primero se conecta. Solo sirve una vez.",
        "de": "Geben Sie diesen Code nie weiter, auch nicht als Screenshot: Wer ihn zuerst eingibt, verbindet sich. Er gilt nur einmal.",
        "it": "Non condivida mai questo codice, neanche in uno screenshot: chi lo digita per primo si collega. Vale una sola volta.",
        "nl": "Deel deze code nooit, ook niet in een schermafbeelding: wie hem eerst typt, maakt verbinding. Hij werkt één keer.",
        "pt": "Nunca partilhe este código, nem numa captura de ecrã: quem o escrever primeiro liga-se. Só funciona uma vez.",
    },
    "page_request": {
        "en": "{name} (typed by {who}) wants to connect.",
        "fr": "{name} (saisi par {who}) demande à se connecter.",
        "es": "{name} (escrito por {who}) pide conectarse.",
        "de": "{name} (eingegeben von {who}) möchte sich verbinden.",
        "it": "{name} (digitato da {who}) chiede di collegarsi.",
        "nl": "{name} (getypt door {who}) wil verbinding maken.",
        "pt": "{name} (escrito por {who}) pede para se ligar.",
    },
    "page_request_note": {
        "en": "Nothing is read before you approve. Refuse if you did not type the code.",
        "fr": "Rien n'est lu avant votre approbation. Refusez si vous n'avez pas saisi le code.",
        "es": "No se lee nada antes de su aprobación. Rechace si no escribió el código.",
        "de": "Vor Ihrer Genehmigung wird nichts gelesen. Lehnen Sie ab, wenn Sie den Code nicht eingegeben haben.",
        "it": "Nulla viene letto prima della sua approvazione. Rifiuti se non ha digitato lei il codice.",
        "nl": "Er wordt niets gelezen vóór uw goedkeuring. Weiger als u de code niet hebt getypt.",
        "pt": "Nada é lido antes da sua aprovação. Recuse se não escreveu o código.",
    },
    "page_request_ref": {
        "en": "Workspace id {ref}, code typed at {time}.",
        "fr": "Id de l'espace {ref}, code saisi le {time}.",
        "es": "Id del espacio {ref}, código escrito el {time}.",
        "de": "Arbeitsbereich-ID {ref}, Code eingegeben am {time}.",
        "it": "Id dello spazio {ref}, codice digitato il {time}.",
        "nl": "Werkruimte-id {ref}, code getypt op {time}.",
        "pt": "Id do espaço {ref}, código escrito em {time}.",
    },
    "page_connected": {
        "en": "Connected without opening a port: {name}, since {time}.",
        "fr": "Connecté sans ouvrir de port : {name}, depuis le {time}.",
        "es": "Conectado sin abrir ningún puerto: {name}, desde {time}.",
        "de": "Verbunden ohne offenen Port: {name}, seit {time}.",
        "it": "Collegato senza aprire porte: {name}, dal {time}.",
        "nl": "Verbonden zonder poort te openen: {name}, sinds {time}.",
        "pt": "Ligado sem abrir portas: {name}, desde {time}.",
    },
    "page_connected_auto": {
        "en": "Approved automatically: same verified email.",
        "fr": "Approuvé automatiquement : même e-mail vérifié.",
        "es": "Aprobado automáticamente: mismo correo verificado.",
        "de": "Automatisch genehmigt: gleiche bestätigte E-Mail.",
        "it": "Approvato automaticamente: stessa email verificata.",
        "nl": "Automatisch goedgekeurd: zelfde geverifieerde e-mail.",
        "pt": "Aprovado automaticamente: mesmo e-mail verificado.",
    },
    "page_owner_admin": {
        "en": "The reporting user is an Odoo administrator. A dedicated Odoo user with only the access it needs is safer.",
        "fr": "L'utilisateur de reporting est administrateur Odoo. Un utilisateur Odoo dédié, avec juste les accès nécessaires, est plus sûr.",
        "es": "El usuario de informes es administrador de Odoo. Un usuario de Odoo dedicado, solo con los accesos necesarios, es más seguro.",
        "de": "Der Berichtsbenutzer ist Odoo-Administrator. Ein eigener Odoo-Benutzer mit nur den nötigen Rechten ist sicherer.",
        "it": "L'utente di reporting è amministratore Odoo. Un utente Odoo dedicato, con solo gli accessi necessari, è più sicuro.",
        "nl": "De rapportagegebruiker is Odoo-beheerder. Een aparte Odoo-gebruiker met alleen de nodige rechten is veiliger.",
        "pt": "O utilizador de relatórios é administrador do Odoo. Um utilizador do Odoo dedicado, só com os acessos necessários, é mais seguro.",
    },
    # A pairing STYD does not know any more (an archived connection, a restore):
    # a warning on the pairing screen, never "Connected".
    "page_stale": {
        "en": "{name}: not connected. Speak To Your Database does not know this pairing any more.",
        "fr": "{name} : non connecté. Speak To Your Database ne connaît plus cet appairage.",
        "es": "{name}: no conectado. Speak To Your Database ya no conoce esta vinculación.",
        "de": "{name}: nicht verbunden. Speak To Your Database kennt diese Kopplung nicht mehr.",
        "it": "{name}: non collegato. Speak To Your Database non conosce più questo abbinamento.",
        "nl": "{name}: niet verbonden. Speak To Your Database kent deze koppeling niet meer.",
        "pt": "{name}: não ligado. O Speak To Your Database já não conhece esta ligação.",
    },
    "page_stale_next": {
        "en": "Show a new code and enter it in Speak To Your Database. Once you approve the new pairing, the old one is removed here.",
        "fr": "Affichez un nouveau code et saisissez-le dans Speak To Your Database. Dès que vous approuvez le nouvel appairage, l'ancien est retiré ici.",
        "es": "Muestre un nuevo código e introdúzcalo en Speak To Your Database. En cuanto apruebe la nueva vinculación, la antigua se quita de aquí.",
        "de": "Zeigen Sie einen neuen Code an und geben Sie ihn in Speak To Your Database ein. Sobald Sie die neue Kopplung genehmigen, wird die alte hier entfernt.",
        "it": "Mostri un nuovo codice e lo inserisca in Speak To Your Database. Appena approva il nuovo abbinamento, quello vecchio viene tolto da qui.",
        "nl": "Toon een nieuwe code en voer die in Speak To Your Database in. Zodra u de nieuwe koppeling goedkeurt, wordt de oude hier verwijderd.",
        "pt": "Mostre um novo código e introduza-o no Speak To Your Database. Assim que aprovar a nova ligação, a antiga é retirada daqui.",
    },
    # Why a pairing waits for an approval instead of being approved automatically.
    "page_auto_no_email": {
        "en": "Not approved automatically: Speak To Your Database did not send a verified email for the person who typed the code.",
        "fr": "Non approuvé automatiquement : Speak To Your Database n'a pas envoyé d'e-mail vérifié pour la personne qui a saisi le code.",
        "es": "No aprobado automáticamente: Speak To Your Database no envió un correo verificado de la persona que escribió el código.",
        "de": "Nicht automatisch genehmigt: Speak To Your Database hat keine bestätigte E-Mail der Person gesendet, die den Code eingegeben hat.",
        "it": "Non approvato automaticamente: Speak To Your Database non ha inviato un'email verificata della persona che ha digitato il codice.",
        "nl": "Niet automatisch goedgekeurd: Speak To Your Database heeft geen geverifieerde e-mail gestuurd van wie de code typte.",
        "pt": "Não aprovado automaticamente: o Speak To Your Database não enviou um e-mail verificado da pessoa que escreveu o código.",
    },
    "page_auto_other_email": {
        "en": "Not approved automatically: that email is not the email or login of the administrator who showed the code.",
        "fr": "Non approuvé automatiquement : cet e-mail n'est pas l'e-mail ou l'identifiant de l'administrateur qui a affiché le code.",
        "es": "No aprobado automáticamente: ese correo no es el correo ni el usuario del administrador que mostró el código.",
        "de": "Nicht automatisch genehmigt: Diese E-Mail ist weder die E-Mail noch das Login des Administrators, der den Code angezeigt hat.",
        "it": "Non approvato automaticamente: quell'email non è l'email né il login dell'amministratore che ha mostrato il codice.",
        "nl": "Niet automatisch goedgekeurd: dat e-mailadres is niet het e-mailadres of de login van de beheerder die de code toonde.",
        "pt": "Não aprovado automaticamente: esse e-mail não é o e-mail nem o login do administrador que mostrou o código.",
    },
    "page_auto_not_requester": {
        "en": "Not approved automatically: whoever showed the code is no longer an Odoo administrator.",
        "fr": "Non approuvé automatiquement : la personne qui a affiché le code n'est plus administrateur Odoo.",
        "es": "No aprobado automáticamente: quien mostró el código ya no es administrador de Odoo.",
        "de": "Nicht automatisch genehmigt: Wer den Code angezeigt hat, ist kein Odoo-Administrator mehr.",
        "it": "Non approvato automaticamente: chi ha mostrato il codice non è più amministratore Odoo.",
        "nl": "Niet automatisch goedgekeurd: wie de code toonde, is geen Odoo-beheerder meer.",
        "pt": "Não aprovado automaticamente: quem mostrou o código já não é administrador do Odoo.",
    },
    # Discuss: a pairing request for the administrator who showed the code, with
    # Approve / Refuse buttons; and the line once it was approved automatically.
    "pairing_request": {
        "en": "{name} (typed by {who}) wants to connect to this Odoo.",
        "fr": "{name} (saisi par {who}) demande à se connecter à cet Odoo.",
        "es": "{name} (escrito por {who}) pide conectarse a este Odoo.",
        "de": "{name} (eingegeben von {who}) möchte sich mit diesem Odoo verbinden.",
        "it": "{name} (digitato da {who}) chiede di collegarsi a questo Odoo.",
        "nl": "{name} (getypt door {who}) wil verbinding maken met deze Odoo.",
        "pt": "{name} (escrito por {who}) pede para se ligar a este Odoo.",
    },
    "pairing_request_note": {
        "en": "Nothing is read before you approve.",
        "fr": "Rien n'est lu avant votre approbation.",
        "es": "No se lee nada antes de su aprobación.",
        "de": "Vor Ihrer Genehmigung wird nichts gelesen.",
        "it": "Nulla viene letto prima della sua approvazione.",
        "nl": "Er wordt niets gelezen vóór uw goedkeuring.",
        "pt": "Nada é lido antes da sua aprovação.",
    },
    "pairing_auto_approved": {
        "en": "Connected: {name} (typed by {who}) was approved automatically, same verified email as yours. Ask me a question here.",
        "fr": "Connecté : {name} (saisi par {who}) a été approuvé automatiquement, même e-mail vérifié que le vôtre. Posez-moi une question ici.",
        "es": "Conectado: {name} (escrito por {who}) se aprobó automáticamente, mismo correo verificado que el suyo. Hágame una pregunta aquí.",
        "de": "Verbunden: {name} (eingegeben von {who}) wurde automatisch genehmigt, gleiche bestätigte E-Mail wie Ihre. Stellen Sie mir hier eine Frage.",
        "it": "Collegato: {name} (digitato da {who}) è stato approvato automaticamente, stessa email verificata della sua. Mi faccia una domanda qui.",
        "nl": "Verbonden: {name} (getypt door {who}) is automatisch goedgekeurd, zelfde geverifieerde e-mail als de uwe. Stel mij hier een vraag.",
        "pt": "Ligado: {name} (escrito por {who}) foi aprovado automaticamente, mesmo e-mail verificado que o seu. Faça-me aqui uma pergunta.",
    },
    # discuss.v2 (bridge_discuss_v2): the button and the notes under a cut table.
    "open_in_styd": {
        "en": "Open in STYD", "fr": "Ouvrir dans STYD", "es": "Abrir en STYD", "de": "In STYD öffnen",
        "it": "Apri in STYD", "nl": "Openen in STYD", "pt": "Abrir no STYD",
    },
    "v2_cut_rows": {
        "en": "Showing {rows} of {total} rows. The full table is attached: {file}.",
        "fr": "{rows} lignes affichées sur {total}. Le tableau complet est joint : {file}.",
        "es": "Se muestran {rows} de {total} filas. La tabla completa va adjunta: {file}.",
        "de": "{rows} von {total} Zeilen angezeigt. Die vollständige Tabelle ist angehängt: {file}.",
        "it": "Mostrate {rows} righe su {total}. La tabella completa è allegata: {file}.",
        "nl": "{rows} van {total} rijen getoond. De volledige tabel is bijgevoegd: {file}.",
        "pt": "A mostrar {rows} de {total} linhas. A tabela completa está em anexo: {file}.",
    },
    "v2_cut_cols": {
        "en": "Showing {cols} of {all_cols} columns. The full table is attached: {file}.",
        "fr": "{cols} colonnes affichées sur {all_cols}. Le tableau complet est joint : {file}.",
        "es": "Se muestran {cols} de {all_cols} columnas. La tabla completa va adjunta: {file}.",
        "de": "{cols} von {all_cols} Spalten angezeigt. Die vollständige Tabelle ist angehängt: {file}.",
        "it": "Mostrate {cols} colonne su {all_cols}. La tabella completa è allegata: {file}.",
        "nl": "{cols} van {all_cols} kolommen getoond. De volledige tabel is bijgevoegd: {file}.",
        "pt": "A mostrar {cols} de {all_cols} colunas. A tabela completa está em anexo: {file}.",
    },
    "v2_cut_both": {
        "en": "Showing {rows} of {total} rows and {cols} of {all_cols} columns. The full table is attached: {file}.",
        "fr": "{rows} lignes sur {total} et {cols} colonnes sur {all_cols} affichées. Le tableau complet est joint : {file}.",
        "es": "Se muestran {rows} de {total} filas y {cols} de {all_cols} columnas. La tabla completa va adjunta: {file}.",
        "de": "{rows} von {total} Zeilen und {cols} von {all_cols} Spalten angezeigt. Die vollständige Tabelle ist angehängt: {file}.",
        "it": "Mostrate {rows} righe su {total} e {cols} colonne su {all_cols}. La tabella completa è allegata: {file}.",
        "nl": "{rows} van {total} rijen en {cols} van {all_cols} kolommen getoond. De volledige tabel is bijgevoegd: {file}.",
        "pt": "A mostrar {rows} de {total} linhas e {cols} de {all_cols} colunas. A tabela completa está em anexo: {file}.",
    },
    "v2_file_partial": {
        "en": "The file holds {rows} of {total} rows.",
        "fr": "Le fichier contient {rows} lignes sur {total}.",
        "es": "El archivo contiene {rows} de {total} filas.",
        "de": "Die Datei enthält {rows} von {total} Zeilen.",
        "it": "Il file contiene {rows} righe su {total}.",
        "nl": "Het bestand bevat {rows} van {total} rijen.",
        "pt": "O ficheiro contém {rows} de {total} linhas.",
    },
    # 0.12.2: the button under STYD's join reply (join_url below).
    "join_button": {
        "en": "Join your team on Speak To Your Database",
        "fr": "Rejoindre votre équipe sur Speak To Your Database",
        "es": "Unirse a su equipo en Speak To Your Database",
        "de": "Ihrem Team bei Speak To Your Database beitreten",
        "it": "Unisciti al tuo team su Speak To Your Database",
        "nl": "Sluit u aan bij uw team op Speak To Your Database",
        "pt": "Juntar-se à sua equipa no Speak To Your Database",
    },
    "yes": {"en": "Yes", "fr": "Oui", "es": "Sí", "de": "Ja", "it": "Sì", "nl": "Ja", "pt": "Sim"},
    "no": {"en": "No", "fr": "Non", "es": "No", "de": "Nein", "it": "No", "nl": "Nee", "pt": "Não"},
}

# Codes the hub may refuse a question with (ack accepted:false), and what the bot says.
REFUSAL_MESSAGE_KEYS = {
    "discuss_off": "discuss_off",
    "member_unknown": "member_unknown",
    "member_not_allowed": "not_allowed",
    "prompts_exhausted": "prompts_exhausted",
    "rate_limited": "rate_user",
    "not_paired": "not_connected",
    "channel_offline": "not_connected",
}


def lang_key(lang):
    code = str(lang or "en").split("_")[0].split("-")[0].lower()
    return code if code in LANGS else "en"


def say(key, lang, **values):
    texts = MESSAGES[key]
    text = texts.get(lang_key(lang)) or texts["en"]
    return text.format(**values) if values else text


# ---------------------------------------------------------------------------
# secrets never reach Discuss
# ---------------------------------------------------------------------------
HIDDEN = "[hidden]"
_SECRET_PATTERNS = (
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),       # JWT
    re.compile(r"\b(?:sk|rk)[-_](?:live|test|proj|ant)?[-_]?[A-Za-z0-9_-]{16,}"),      # API keys
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),                                      # GitHub
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),                                    # Slack
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                                              # AWS
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"),
    re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])"),              # channel secret shape
)
_KEY_VALUE = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|api[_ -]?key|access[_ -]?token|refresh[_ -]?token|token)\b(\s*[:=]\s*)(\S+)")


def redact(text, known_secrets=()):
    """Hide the module's own secrets and anything shaped like a credential."""
    if not text:
        return text
    out = str(text)
    for secret in known_secrets or ():
        if secret and len(secret) >= 8:
            out = out.replace(secret, HIDDEN)
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub(HIDDEN, out)
    out = _KEY_VALUE.sub(lambda m: m.group(1) + m.group(2) + HIDDEN, out)
    return out


# ---------------------------------------------------------------------------
# no clickable link in what the bot posts
# ---------------------------------------------------------------------------
# An address in an answer is shown, never linked: the scheme is dropped and the
# dots of the host are bracketed (example[.]com), so neither Odoo nor a mail
# client turns it into a link.
_URL_RE = re.compile(r"(?i)\b(?:[a-z][a-z0-9+.-]{1,15}://|www\.)[^\s<>\"']+")


def _delink_match(match):
    text = match.group(0)
    if "://" in text:
        text = text.split("://", 1)[1]
    host, sep, rest = text.partition("/")
    return host.replace(".", "[.]") + sep + rest


def delink(text):
    """The text with every web address made plain (not clickable)."""
    if not text:
        return text
    return _URL_RE.sub(_delink_match, str(text))


def _plain(text, secrets):
    """Text from STYD as the bot shows it: secrets hidden, addresses not links."""
    return delink(redact(text, secrets))


# ---------------------------------------------------------------------------
# the one exception: the join button (0.12.2)
# ---------------------------------------------------------------------------
# STYD's ``join_required`` refusal carries its personal join link twice: in
# the message (shown defused, as every address) and in a top-level ``action``
# (B2_PROTOCOL.md section 18). That one address becomes a button, only when
# it is https, on exactly the host of the hub this module is set to pair
# with (the module's own setting, never a value from the message), on the
# path /join/odoo, with one parameter t holding a token. The button is
# rebuilt from those checked parts. Anything else: no button, as before.
JOIN_PATH = "/join/odoo"
JOIN_LABEL_MAX = 80
JOIN_URL_MAX = 2048
_JOIN_TOKEN_RE = re.compile(r"[A-Za-z0-9._~-]{1,1024}")
_JOIN_URL_CHARS_RE = re.compile(r"[A-Za-z0-9._~:/?=%-]+")
JOIN_BUTTON = Markup('<p><a class="btn btn-primary" href="%s" target="_blank" '
                     'rel="noopener noreferrer" role="button"><strong>%s %s</strong></a></p>')


def _join_action(args, answer):
    """The ``action`` of a join_required refusal, kept as {"url": ...} when it
    has the protocol's shape; None for every other answer or shape."""
    if answer["status"] != "refused" or (answer.get("refusal") or {}).get("code") != "join_required":
        return None
    action = args.get("action")
    if not isinstance(action, dict) or action.get("type") != "open_url":
        return None
    label, url = action.get("label"), action.get("url")
    if not isinstance(label, str) or not label.strip() or len(label) > JOIN_LABEL_MAX:
        return None
    if not isinstance(url, str) or len(url) > JOIN_URL_MAX:
        return None
    return {"url": url}


def join_url(action, origin):
    """The join button's address, or None. ``origin``: the hub's
    ``https://host`` from this module's own setting."""
    if not isinstance(action, dict) or not isinstance(origin, str):
        return None
    url = action.get("url")
    if not isinstance(url, str) or len(url) > JOIN_URL_MAX or not _JOIN_URL_CHARS_RE.fullmatch(url):
        return None  # no credentials (@), no fragment (#), no space, no backslash
    home = urllib.parse.urlsplit(origin)
    if home.scheme != "https" or not home.hostname or home.username is not None \
            or home.path not in ("", "/") or home.query or home.fragment:
        return None
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.username is not None or parts.fragment:
        return None
    if parts.netloc.lower() != home.netloc.lower():
        return None  # exactly the paired host: not a look-alike, not a sub-domain
    if parts.path != JOIN_PATH:
        return None
    try:
        query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return None
    if len(query) != 1 or query[0][0] != "t" or not _JOIN_TOKEN_RE.fullmatch(query[0][1]):
        return None
    return "https://%s%s?t=%s" % (home.netloc.lower(), JOIN_PATH, query[0][1])


# ---------------------------------------------------------------------------
# the question
# ---------------------------------------------------------------------------
def extract_question(body_html, bot_partner_id, bot_name):
    """Plain text of a Discuss message, without the bot's mention. Returns
    ``(text, truncated)``. The text is data: it is only ever sent to STYD as a
    JSON string."""
    text = ""
    body = str(body_html or "")
    if body.strip():
        try:
            from lxml import html as lhtml
            root = lhtml.fragment_fromstring(body, create_parent="div")
            for anchor in root.xpath("//a[@data-oe-model='res.partner']"):
                if anchor.get("data-oe-id") == str(bot_partner_id):
                    anchor.drop_tree()
            for br in root.xpath("//br"):
                br.tail = "\n" + (br.tail or "")
            text = root.text_content()
        except Exception:  # not HTML: keep the raw text
            text = re.sub(r"<[^>]*>", " ", body)
    if bot_name:
        text = text.replace("@" + bot_name, " ")
    text = re.sub(r"[ \t\r\f\v ]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    truncated = len(text) > QUESTION_MAX
    return text[:QUESTION_MAX], truncated


# ---------------------------------------------------------------------------
# the answer (hub -> module, discuss_answer args)
# ---------------------------------------------------------------------------
class AnswerError(ValueError):
    pass


def _cap_str(value, limit):
    if value is None:
        return None
    if not isinstance(value, str):
        raise AnswerError("bad_answer")
    return value[:limit]


def _cell(value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return value[:CELL_MAX]
    return str(value)[:CELL_MAX]


def _problem(value, limit):
    """{code, message} of a refusal or an error, capped; None when absent."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise AnswerError("bad_answer")
    code = value.get("code")
    code = code if isinstance(code, str) and CODE_RE.match(code) else None
    message = value.get("message")
    message = message[:limit] if isinstance(message, str) else None
    return {"code": code, "message": message}


def validate_answer(args):
    """Check and normalise the args of a ``discuss_answer``. Raises AnswerError."""
    if not isinstance(args, dict):
        raise AnswerError("bad_answer")
    qid = args.get("question_id")
    if not isinstance(qid, str) or not proto.QUESTION_ID_RE.match(qid):
        raise AnswerError("bad_answer")
    status = args.get("status")
    if status not in ANSWER_STATUSES:
        raise AnswerError("bad_answer")
    lang = args.get("lang")
    lang = lang if isinstance(lang, str) and LANG_RE.match(lang) else None
    tables = []
    raw_tables = args.get("tables") or []
    if not isinstance(raw_tables, list):
        raise AnswerError("bad_answer")
    for raw in raw_tables[:TABLES_MAX]:
        if not isinstance(raw, dict) or not isinstance(raw.get("columns"), list) \
                or not isinstance(raw.get("rows") or [], list):
            raise AnswerError("bad_answer")
        columns = [str(c)[:TITLE_MAX] for c in raw["columns"][:COLUMNS_MAX]]
        if not columns:
            continue
        rows = []
        for row in (raw.get("rows") or [])[:ROWS_MAX]:
            if not isinstance(row, list):
                raise AnswerError("bad_answer")
            cells = [_cell(v) for v in row[:len(columns)]]
            cells += [None] * (len(columns) - len(cells))
            rows.append(cells)
        total = raw.get("total_rows")
        total = total if isinstance(total, int) and not isinstance(total, bool) and total >= len(rows) else None
        title = raw.get("title")
        tables.append({
            "title": title[:TITLE_MAX] if isinstance(title, str) else None,
            "columns": columns,
            "rows": rows,
            "total_rows": total,
        })
    answer = {
        "question_id": qid,
        "status": status,
        "lang": lang,
        "text": _cap_str(args.get("text"), ANSWER_TEXT_MAX),
        "understood_as": _cap_str(args.get("understood_as"), UNDERSTOOD_MAX),
        "tables": tables,
        "refusal": _problem(args.get("refusal"), MESSAGE_MAX),
        "error": _problem(args.get("error"), MESSAGE_MAX),
    }
    if status == "answered" and not (answer["text"] or answer["tables"]):
        raise AnswerError("bad_answer")
    action = _join_action(args, answer)
    if action:
        answer["action"] = action
    return answer


def _paragraphs(text, secrets):
    parts = []
    for block in re.split(r"\n\s*\n", _plain(text, secrets).strip()):
        if block.strip():
            lines = [escape(line) for line in block.strip().split("\n")]
            parts.append(Markup("<p>%s</p>") % Markup("<br/>").join(lines))
    return Markup("").join(parts)


def _cell_text(value, lang):
    if value is None:
        return ""
    if value is True:
        return say("yes", lang)
    if value is False:
        return say("no", lang)
    return str(value)


def _table(table, lang, secrets):
    head = Markup("").join(
        Markup("<th>%s</th>") % _plain(col, secrets) for col in table["columns"])
    body = []
    for row in table["rows"]:
        cells = []
        for value in row:
            numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
            cell = _plain(_cell_text(value, lang), secrets)
            cells.append((Markup('<td class="text-end">%s</td>') if numeric else Markup("<td>%s</td>")) % cell)
        body.append(Markup("<tr>%s</tr>") % Markup("").join(cells))
    html = Markup("")
    if table.get("title"):
        html += Markup("<p><strong>%s</strong></p>") % _plain(table["title"], secrets)
    html += Markup('<table class="table table-sm table-bordered"><thead><tr>%s</tr></thead><tbody>%s</tbody></table>') % (
        head, Markup("").join(body))
    total = table.get("total_rows")
    if total and total > len(table["rows"]):
        html += Markup("<p><em>%s</em></p>") % say("rows_shown", lang, shown=len(table["rows"]), total=total)
    return html


def render_answer(answer, user_lang, secrets=(), join_origin=None):
    """The bot's message for a validated answer (Markup; everything escaped).
    ``join_origin``: the hub's origin when a join button may be shown here."""
    lang = answer.get("lang") or user_lang
    status = answer["status"]
    if status == "refused":
        problem = answer.get("refusal") or {}
        text = problem.get("message") or say("refused", lang)
        html = _paragraphs(text, secrets)
        url = join_url(answer.get("action"), join_origin) if problem.get("code") == "join_required" else None
        if url:
            html += JOIN_BUTTON % (url, ARROW, say("join_button", lang))
        return html
    if status == "error":
        problem = answer.get("error") or {}
        text = problem.get("message") or say("error", lang)
        return _paragraphs(text, secrets)
    html = Markup("")
    if answer.get("understood_as"):
        html += Markup("<p><em>%s: %s</em></p>") % (
            say("understood_as", lang), _plain(answer["understood_as"], secrets))
    if answer.get("text"):
        html += _paragraphs(answer["text"], secrets)
    for table in answer.get("tables") or []:
        html += _table(table, lang, secrets)
    return html


def bot_line(key, lang):
    """One of the bot's own lines, as a message body."""
    return Markup("<p>%s</p>") % say(key, lang)



ARROW = "\u2192"


def action_link(url, label):
    """A link to one of the module's own screens, on its own line and styled as
    an Odoo button so that it does not read as text in the chat. ``url`` is
    built by the module (a path on this Odoo, never a value from STYD or from a
    user)."""
    if not url.startswith("/") or url.startswith("//"):
        raise ValueError("guide_line: the link must be a path on this Odoo")
    return Markup('<p><a href="%s" class="btn btn-primary" role="button"><strong>%s %s</strong></a></p>') % (
        url, ARROW, label)


def guide_line(keys, lang, url=None, link_key=None, steps=(), tail=(), values=None):
    """The bot's "not connected" message: a headline (``keys``), the link to the
    screen where it is fixed (first, on its own line, as a button), numbered
    ``steps``, then ``tail`` lines. Every text is one of the bot's own."""
    values = values or {}
    html = Markup("<p>%s</p>") % Markup(" ").join(say(key, lang, **values) for key in keys)
    if url and link_key:
        html += action_link(url, say(link_key, lang))
    if steps:
        html += Markup("<ol>%s</ol>") % Markup("").join(
            Markup("<li>%s</li>") % say(key, lang, **values) for key in steps)
    for key in tail:
        html += Markup("<p>%s</p>") % say(key, lang, **values)
    return html


def claimant(email, domain):
    """Who typed the code, as the screens show it: the verified email STYD sent,
    else the email domain, else "-". Data from STYD: addresses never links."""
    return delink(email or domain or "-")


def pairing_request_line(lang, name, who, approve_url, refuse_url):
    """The pairing request for the administrator who showed the code: one line,
    then Approve and Refuse as buttons (links to this Odoo, built by the module,
    carrying a one-time token), then one short note."""
    for url in (approve_url, refuse_url):
        if not url.startswith("/") or url.startswith("//"):
            raise ValueError("pairing_request_line: the link must be a path on this Odoo")
    html = Markup("<p>%s</p>") % say("pairing_request", lang, name=delink(name or "-"), who=who)
    html += Markup('<p><a href="%s" class="btn btn-primary" role="button"><strong>Approve</strong></a> '
                   '<a href="%s" class="btn btn-secondary" role="button">Refuse</a></p>') % (approve_url, refuse_url)
    html += Markup("<p>%s</p>") % say("pairing_request_note", lang)
    return html


def pairing_auto_approved_line(lang, name, who, url=None):
    """Once a pairing was approved automatically: one line, and the pairing
    screen as a button (to see it or disconnect)."""
    return guide_line(["pairing_auto_approved"], lang, url, "open_pairing_screen",
                      values={"name": delink(name or "-"), "who": who})


def pairing_waiting_line(lang, name, ref, domain, url=None):
    """The message every Odoo admin gets when a pairing waits for approval, with
    the link to the pairing screen. The values come from STYD: escaped,
    addresses not links."""
    values = {"name": delink(name or "-"), "ref": ref or "-", "domain": delink(domain or "-")}
    return guide_line(["pairing_waiting"], lang, url, "open_pairing_screen",
                      steps=("pairing_check", "pairing_decide"), values=values)
