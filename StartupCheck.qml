import QtQuick
import qs.Common

QtObject {
    function check(done) {
        Proc.runCommand(null, ["sh", "-c", "command -v python3"], (output, exitCode) => {
            if (exitCode === 0) {
                done(null);
                return;
            }
            done({
                title: I18n.trFor("duxArt", "python3 is required"),
                details: I18n.trFor("duxArt", "DuxArt compares covers with a small Python script. Install python3 from your distribution, then enable the plugin again.")
            });
        }, 0, 5000);
    }
}
