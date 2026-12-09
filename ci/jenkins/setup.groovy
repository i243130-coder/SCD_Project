// First start only: admin user, the three credentials and the pipeline job, from files in $JENKINS_HOME/setup
// (copied in by scripts/jenkins_up.sh). The files are deleted afterwards; Jenkins keeps the values encrypted.
import com.cloudbees.plugins.credentials.*
import com.cloudbees.plugins.credentials.domains.Domain
import com.cloudbees.plugins.credentials.impl.UsernamePasswordCredentialsImpl
import hudson.plugins.git.*
import hudson.security.*
import hudson.util.Secret
import jenkins.model.Jenkins
import org.jenkinsci.plugins.plaincredentials.impl.*
import org.jenkinsci.plugins.workflow.cps.CpsScmFlowDefinition
import org.jenkinsci.plugins.workflow.job.WorkflowJob

def j = Jenkins.get()
def dir = new File(j.rootDir, 'setup')
if (!dir.exists()) return
def read = { new File(dir, it).text.trim() }

def realm = new HudsonPrivateSecurityRealm(false)
realm.createAccount('admin', read('admin-password'))
j.securityRealm = realm
def auth = new FullControlOnceLoggedInAuthorizationStrategy()
auth.allowAnonymousRead = false
j.authorizationStrategy = auth
j.numExecutors = 1

def store = SystemCredentialsProvider.instance.store
def g = CredentialsScope.GLOBAL
def kube = SecretBytes.fromBytes(new File(dir, 'kubeconfig').bytes)
store.addCredentials(Domain.global(), new FileCredentialsImpl(g, 'kubeconfig-test', 'test cluster', 'kubeconfig', kube))
store.addCredentials(Domain.global(), new StringCredentialsImpl(g, 'registry-url', 'registry', Secret.fromString(read('registry-url'))))
// the local registry has no login; any user works
store.addCredentials(Domain.global(), new UsernamePasswordCredentialsImpl(g, 'registry', 'registry login', 'local', 'local-registry'))

def job = j.createProject(WorkflowJob, 'idea-validator')
def scm = new GitSCM([new UserRemoteConfig(read('git-url'), null, null, null)], [new BranchSpec('*/' + read('git-branch'))], null, null, [])
job.definition = new CpsScmFlowDefinition(scm, 'Jenkinsfile')
job.save()
j.save()
dir.deleteDir()
