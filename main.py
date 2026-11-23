from dify_plugin import DifyPluginEnv, Plugin

# A tool waits up to 9 minutes for a long conversion (Dify stops a tool call after 10 by default).
plugin = Plugin(DifyPluginEnv(MAX_REQUEST_TIMEOUT=600))

if __name__ == "__main__":
    plugin.run()
