
document.addEventListener("DOMContentLoaded", () => {
    const studio = document.getElementById("teacherStudio");
    if (!studio) return;

    const toast = document.getElementById("studioToast");

    let elapsedSeconds = 0;
    let micEnabled = true;
    let cameraEnabled = true;
    let recordingPreview = false;
    let toastTimeout;

    const showToast = (message) => {
        if (!toast) return;

        toast.textContent = message;
        toast.classList.add("show");

        window.clearTimeout(toastTimeout);
        toastTimeout = window.setTimeout(() => {
            toast.classList.remove("show");
        }, 2600);
    };

    // --------------------------------------------------
    // Preview timer
    // This measures time on this page only.
    // It is not the official live session timer yet.
    // --------------------------------------------------

    const timerElement = document.getElementById("sessionTimer");

    const updateTimer = () => {
        elapsedSeconds += 1;

        const hours = String(Math.floor(elapsedSeconds / 3600)).padStart(2, "0");
        const minutes = String(Math.floor((elapsedSeconds % 3600) / 60)).padStart(2, "0");
        const seconds = String(elapsedSeconds % 60).padStart(2, "0");

        if (timerElement) {
            timerElement.textContent = `${hours}:${minutes}:${seconds}`;
        }
    };

    window.setInterval(updateTimer, 1000);

    // --------------------------------------------------
    // Teaching workspace tools
    // --------------------------------------------------

    const toolContent = {
        pdf: {
            title: "PDF Workspace",
            message: "PDF viewer will be connected here."
        },
        ppt: {
            title: "PowerPoint Workspace",
            message: "PowerPoint presentation viewer will be connected here."
        },
        whiteboard: {
            title: "Interactive Whiteboard",
            message: "Drawing tools and whiteboard canvas will appear here."
        },
        screen: {
            title: "Screen Sharing",
            message: "Screen sharing will be connected through LiveKit."
        }
    };

    const toolButtons = document.querySelectorAll("[data-tool]");
    const workspaceTitle = document.getElementById("workspaceTitle");
    const workspaceMessage = document.getElementById("workspaceMessage");
    const workspaceIcon = document.querySelector(".workspace-icon");

    toolButtons.forEach((button) => {
        button.addEventListener("click", () => {
            const selectedTool = button.dataset.tool;
            const content = toolContent[selectedTool];

            if (!content) return;

            toolButtons.forEach((item) => item.classList.remove("active"));
            button.classList.add("active");

            if (workspaceTitle) workspaceTitle.textContent = content.title;
            if (workspaceMessage) workspaceMessage.textContent = content.message;

            if (workspaceIcon) {
                const icons = {
                    pdf: "▤",
                    ppt: "▧",
                    whiteboard: "✎",
                    screen: "▣"
                };

                workspaceIcon.textContent = icons[selectedTool] || "▤";
            }

            showToast(`${content.title} selected`);
        });
    });

    // --------------------------------------------------
    // Right panel tabs
    // --------------------------------------------------

    const sideTabs = document.querySelectorAll("[data-tab]");
    const sideContents = document.querySelectorAll(".side-content");

    sideTabs.forEach((tab) => {
        tab.addEventListener("click", () => {
            const selectedTab = tab.dataset.tab;

            sideTabs.forEach((item) => item.classList.remove("active"));
            sideContents.forEach((content) => content.classList.remove("active"));

            tab.classList.add("active");

            const selectedContent = document.getElementById(`tab-${selectedTab}`);
            if (selectedContent) selectedContent.classList.add("active");
        });
    });

    // --------------------------------------------------
    // Microphone preview toggle
    // This changes the interface only, not the real device.
    // --------------------------------------------------

    const micButton = document.getElementById("micButton");

    micButton?.addEventListener("click", () => {
        micEnabled = !micEnabled;

        micButton.classList.toggle("is-off", !micEnabled);
        micButton.textContent = micEnabled ? "🎙" : "🔇";
        micButton.setAttribute("aria-pressed", String(micEnabled));

        showToast(
            micEnabled
                ? "Microphone preview enabled"
                : "Microphone preview muted"
        );
    });

    // --------------------------------------------------
    // Camera preview toggle
    // This changes the interface only, not the real camera.
    // --------------------------------------------------

    const cameraButton = document.getElementById("cameraButton");
    const videoPlaceholder = document.getElementById("videoPlaceholder");

    cameraButton?.addEventListener("click", () => {
        cameraEnabled = !cameraEnabled;

        cameraButton.classList.toggle("is-off", !cameraEnabled);
        cameraButton.textContent = cameraEnabled ? "▣" : "▢";
        cameraButton.setAttribute("aria-pressed", String(cameraEnabled));

        if (videoPlaceholder) {
            videoPlaceholder.style.opacity = cameraEnabled ? "1" : ".35";
        }

        showToast(
            cameraEnabled
                ? "Camera preview enabled"
                : "Camera preview disabled"
        );
    });

    // --------------------------------------------------
    // Present button
    // --------------------------------------------------

    document.getElementById("presentButton")?.addEventListener("click", () => {
        const screenTool = document.querySelector('[data-tool="screen"]');
        screenTool?.click();

        showToast("Screen sharing is not connected yet");
    });

    // --------------------------------------------------
    // Recording preview toggle
    // No actual recording starts in this version.
    // --------------------------------------------------

    const recordButton = document.getElementById("recordButton");

    recordButton?.addEventListener("click", () => {
        recordingPreview = !recordingPreview;

        recordButton.classList.toggle("is-off", recordingPreview);
        recordButton.textContent = recordingPreview ? "■" : "●";

        showToast(
            recordingPreview
                ? "Recording UI preview enabled — actual recording is not connected"
                : "Recording UI preview stopped — no recording file was created"
        );
    });

    // --------------------------------------------------
    // More button
    // --------------------------------------------------

    document.getElementById("moreButton")?.addEventListener("click", () => {
        showToast("Additional classroom controls will be added here");
    });

    // --------------------------------------------------
    // Local chat preview
    // Messages are only displayed in this browser.
    // They are not saved to Django or sent to participants.
    // --------------------------------------------------

    const chatForm = document.getElementById("chatForm");
    const chatInput = document.getElementById("chatInput");
    const chatMessages = document.getElementById("chatMessages");

    chatForm?.addEventListener("submit", (event) => {
        event.preventDefault();

        const message = chatInput?.value.trim();
        if (!message) return;

        const messageBox = document.createElement("div");
        messageBox.className = "chat-message";

        const author = document.createElement("div");
        author.className = "chat-author";
        author.textContent = "You";

        const messageText = document.createElement("div");
        messageText.textContent = message;

        messageBox.append(author, messageText);
        chatMessages?.appendChild(messageBox);

        if (chatInput) chatInput.value = "";

        if (chatMessages) {
            chatMessages.scrollTop = chatMessages.scrollHeight;
        }
    });

    // --------------------------------------------------
    // Leave class
    // UI preview only. Backend leave action is not connected.
    // --------------------------------------------------

    document.getElementById("leaveButton")?.addEventListener("click", () => {
        const confirmed = window.confirm(
            "Do you want to leave this classroom? The live session should remain active."
        );

        if (!confirmed) return;

        showToast("Leave action is not connected to the backend yet.");

        studio.dispatchEvent(
            new CustomEvent("classroom:leave-requested", {
                bubbles: true
            })
        );
    });

    // --------------------------------------------------
    // End live session
    // UI preview only. Backend end action is not connected.
    // --------------------------------------------------

    document.getElementById("endButton")?.addEventListener("click", () => {
        const confirmed = window.confirm(
            "End the live session for everyone? This action should stop the classroom."
        );

        if (!confirmed) return;

        showToast("End session action is not connected to the backend yet.");

        studio.dispatchEvent(
            new CustomEvent("classroom:end-requested", {
                bubbles: true
            })
        );
    });

    // --------------------------------------------------
    // Initial state
    // --------------------------------------------------

    console.info("NeoLearner Teacher Studio UI loaded.");

    console.info("Live Class ID:", studio.dataset.liveClassId || "Not supplied");
    console.info("Classroom Session ID:", studio.dataset.sessionId || "Not supplied");
    console.info("Classroom Session UUID:", studio.dataset.sessionUuid || "Not supplied");
    console.info("Session Status:", studio.dataset.sessionStatus || "Unknown");

    showToast("Teacher Studio interface loaded");
});
